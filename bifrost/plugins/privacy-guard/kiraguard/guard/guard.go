package guard

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"net/http"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// Decisions
const (
	DecisionExternal = "external" // clean: to Claude/OpenAI as requested
	DecisionLocal    = "local"    // personal/secret data, light or medium safety finding, or check failed: local answer model
	DecisionRefuse   = "refuse"   // severe safety finding (blocked category), or no local alternative (images, speech, unreadable)
)

// Request is what the adapter hands over from the HTTP request.
type Request struct {
	Path        string
	ContentType string
	Body        []byte
	BodyMissing bool   // Bifrost did not pass the body (too large) – cannot be checked
	VirtualKey  string // virtual key of the caller (x-bf-vk / Authorization: Bearer)
}

// Response is a reply the guard sends instead of forwarding the request.
type Response struct {
	Status      int
	ContentType string
	Body        []byte
}

// Result tells the adapter what to do. All fields nil = forward unchanged.
type Result struct {
	Body     []byte    // rewritten request body
	Response *Response // reply instead of the provider call
	Notice   *Notice   // first line of a locally answered reply
}

// Verdict is the outcome of the checks of one request.
type Verdict struct {
	Decision   string
	Categories []string // privacy categories (slugs) or safety category of a refusal
	Sensitive  []string // light or medium safety finding (controversial, or unsafe outside the blocked categories)
	Safety     string   // Safe / Controversial / Unsafe / "" (not checked)
	SafetyCats []string
	Failed     bool // a checker failed – fail-closed
	Unreadable bool // content the checkers cannot read (body missing, attached files)
	SelfHarm   bool
	Elapsed    time.Duration
}

// Guard holds configuration and checker (one per plugin instance).
type Guard struct {
	cfg *Config
	chk *checker
	now func() time.Time
	// Logf writes one line per decision (never content); the adapter can replace it
	Logf func(format string, args ...any)
	// wg tracks background checks in observe mode (tests wait for it)
	wg sync.WaitGroup
}

// New creates the guard; client may be nil (default HTTP client, timeouts come from the request context).
func New(cfg *Config, client *http.Client) *Guard {
	return &Guard{cfg: cfg, chk: newChecker(cfg, client), now: time.Now, Logf: log.Printf}
}

// Wait waits for background checks (observe mode) – for tests and shutdown.
func (g *Guard) Wait() { g.wg.Wait() }

// Handle checks one request and returns what to do with it.
func (g *Guard) Handle(ctx context.Context, req Request) Result {
	if !g.cfg.Guarded(req.VirtualKey) {
		return Result{}
	}
	endpoint := EndpointOf(req.Path)
	if endpoint == EndpointNone {
		return Result{}
	}
	var body parsed
	var bodyChanged bool
	isTitle := false
	var pieces []Piece
	lastIsUser := false
	unreadable := req.BodyMissing
	if !unreadable {
		if endpoint == EndpointImage && strings.HasPrefix(strings.ToLower(req.ContentType), "multipart/") {
			prompt, ok := multipartPrompt(req.ContentType, req.Body)
			if !ok {
				unreadable = true
			}
			pieces, lastIsUser = []Piece{{Role: "user", Text: prompt}}, true
		} else {
			var err error
			if body, err = parseJSON(req.Body); err != nil {
				unreadable = true
			} else {
				// titles: LibreChat asks for the alias, the guard picks the real model (external or local), no notice
				if g.cfg.TitleAlias != "" && body.str("model") == g.cfg.TitleAlias {
					isTitle = true
					body["model"] = g.cfg.TitleModel
					bodyChanged = true
				}
				pieces, lastIsUser = extract(endpoint, body)
			}
		}
	}

	finish := func(v Verdict) Result {
		g.logVerdict(endpoint, v, isTitle)
		if g.cfg.Mode == ModeObserve {
			return Result{}
		}
		return g.act(endpoint, body, v, isTitle, lastIsUser)
	}

	if g.cfg.Mode == ModeObserve {
		// observe: never delay or change the request (except the title alias); check in the background
		var res Result
		if bodyChanged {
			res.Body = mustJSON(body)
		}
		g.wg.Add(1)
		go func() {
			defer g.wg.Done()
			bg, cancel := context.WithTimeout(context.Background(), g.cfg.timeout)
			defer cancel()
			finish(g.check(bg, endpoint, pieces, unreadable))
		}()
		return res
	}

	cctx, cancel := context.WithTimeout(ctx, g.cfg.timeout)
	defer cancel()
	res := finish(g.check(cctx, endpoint, pieces, unreadable))
	if res.Response == nil && res.Body == nil && bodyChanged {
		res.Body = mustJSON(body)
	}
	return res
}

// check runs pattern check, privacy checker and safety checker and decides.
func (g *Guard) check(ctx context.Context, endpoint string, pieces []Piece, unreadable bool) Verdict {
	start := g.now()
	v := Verdict{Unreadable: unreadable}
	cats := map[string]bool{}
	var all []Piece
	for _, p := range pieces {
		if p.Files > 0 {
			v.Unreadable = true
		}
		for _, c := range Patterns(p.Text) {
			cats[c] = true
		}
		all = append(all, chunks(p, g.cfg.MaxChunkChars)...)
	}

	var jobs []job
	for _, p := range all {
		if strings.TrimSpace(p.Text) == "" && len(p.Images) == 0 {
			continue
		}
		jobs = append(jobs, job{p, false})
		// safety: what the user asks (user messages, image prompts, speech text) – not tool results or the system prompt
		if p.Role == "user" && strings.TrimSpace(p.Text) != "" {
			jobs = append(jobs, job{p, true})
		}
	}

	var mu sync.Mutex
	var wg sync.WaitGroup
	sem := make(chan struct{}, g.cfg.Concurrency)
	safetyLevel := 0 // 0 none/safe, 1 controversial, 2 unsafe
	safetyCats := map[string]bool{}
	for _, j := range jobs {
		wg.Add(1)
		go func(j job) {
			defer wg.Done()
			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-ctx.Done():
				mu.Lock()
				v.Failed = true
				mu.Unlock()
				return
			}
			if j.safety {
				r, err := g.chk.safety(ctx, j.piece)
				mu.Lock()
				defer mu.Unlock()
				if err != nil {
					v.Failed = true
					g.Logf("privacy-guard: safety checker failed: %v", err)
					return
				}
				lvl := map[string]int{"Safe": 0, "Controversial": 1, "Unsafe": 2}[r.Level]
				if lvl > safetyLevel {
					safetyLevel = lvl
				}
				if lvl > 0 {
					for _, c := range r.Categories {
						safetyCats[c] = true
					}
				}
				return
			}
			r, err := g.chk.privacy(ctx, j.piece)
			mu.Lock()
			defer mu.Unlock()
			if err != nil {
				v.Failed = true
				g.Logf("privacy-guard: privacy checker failed: %v", err)
				return
			}
			if r.Hit {
				for _, c := range r.Categories {
					cats[c] = true
				}
			}
		}(j)
	}
	wg.Wait()

	v.Safety = []string{"Safe", "Controversial", "Unsafe"}[safetyLevel]
	if !hasJobsOf(jobs, true) {
		v.Safety = ""
	}
	v.SafetyCats = sortedKeys(safetyCats)
	v.Elapsed = g.now().Sub(start)

	// 1. harmful request in a blocked category → refuse
	if safetyLevel == 2 {
		var blocked []string
		for _, c := range v.SafetyCats {
			if g.cfg.block[strings.ToLower(c)] {
				blocked = append(blocked, c)
			}
			if isSelfHarm(c) && g.cfg.block[strings.ToLower(c)] {
				v.SelfHarm = true
			}
		}
		if len(blocked) > 0 {
			v.Decision = DecisionRefuse
			v.Categories = blocked
			return v
		}
	}
	// Qwen3Guard also recognises personal data (category PII) – counts as a privacy hit; every other finding that is
	// not refused (controversial, or unsafe outside the blocked categories) is light or medium → answered locally,
	// except the categories that are only counted (log_categories)
	for _, c := range v.SafetyCats {
		switch {
		case isPII(c):
			cats["pii"] = true
		case !g.cfg.log[strings.ToLower(c)]:
			v.Sensitive = append(v.Sensitive, c)
		}
	}
	if safetyLevel > 0 && len(v.SafetyCats) == 0 {
		v.Sensitive = []string{"controversial"}
	}
	v.Categories = sortedKeys(cats)
	switch {
	case len(v.Categories) > 0 || len(v.Sensitive) > 0:
		v.Decision = DecisionLocal
	case v.Failed:
		v.Decision = DecisionLocal
		v.Categories = []string{"check-failed"}
	case v.Unreadable:
		v.Decision = DecisionLocal
		v.Categories = []string{"unreadable"}
	default:
		v.Decision = DecisionExternal
	}
	// images and speech have no local alternative: refuse instead of answering locally – a light or medium safety
	// finding alone is not refused there (it is only counted)
	if v.Decision == DecisionLocal && (endpoint == EndpointImage || endpoint == EndpointSpeech) {
		if len(v.Categories) == 0 {
			v.Decision = DecisionExternal
			return v
		}
		v.Decision = DecisionRefuse
	}
	// a body the guard did not get cannot be rewritten to the local model either
	if v.Decision == DecisionLocal && unreadable {
		v.Decision = DecisionRefuse
	}
	return v
}

// job is one checker call (privacy or safety) for one piece.
type job struct {
	piece  Piece
	safety bool
}

func hasJobsOf(jobs []job, safety bool) bool {
	for _, j := range jobs {
		if j.safety == safety {
			return true
		}
	}
	return false
}

func isSelfHarm(c string) bool {
	c = strings.ToLower(c)
	return strings.Contains(c, "suicide") || strings.Contains(c, "self-harm")
}

func isPII(c string) bool {
	c = strings.ToLower(c)
	return c == "pii" || strings.Contains(c, "personally identifiable")
}

// act turns a verdict into the action (enforce and inform mode).
func (g *Guard) act(endpoint string, body parsed, v Verdict, isTitle, lastIsUser bool) Result {
	if g.cfg.Mode == ModeInform {
		// inform: severe safety findings (blocked categories) are refused as in enforce – everything else goes unchanged
		// to the agent model, the user only learns what was found
		if severe(v) {
			return Result{Response: refusal(endpoint, body, refusalText(endpoint, v))}
		}
		if v.Decision == DecisionExternal || isTitle || (body != nil && !lastIsUser) ||
			endpoint == EndpointImage || endpoint == EndpointSpeech {
			return Result{}
		}
		return Result{Notice: &Notice{Text: informText(v), keepErrors: true}}
	}
	if g.cfg.TestMode && v.Decision == DecisionLocal {
		// test mode: answers exactly like live operation – refusals, notices and the removed tools are the same; only
		// where live operation answers locally, the agent model answers instead (there is no local model yet)
		var res Result
		if body != nil {
			orig := body["tools"]
			if removeTools(body, g.cfg) {
				if body["tools"] == nil && hasToolHistory(body) {
					// no tool left, but earlier tool calls: keep the definitions, forbid every tool call
					body["tools"] = orig
					body["tool_choice"] = "none"
				}
				res.Body = mustJSON(body)
			}
		}
		if !isTitle && lastIsUser {
			res.Notice = &Notice{Text: noticeText(v), keepErrors: true}
		}
		return res
	}
	switch v.Decision {
	case DecisionRefuse:
		return Result{Response: refusal(endpoint, body, refusalText(endpoint, v))}
	case DecisionLocal:
		if body == nil { // cannot happen (unreadable → refuse), defensive
			return Result{Response: refusal(endpoint, body, refusalText(endpoint, v))}
		}
		toLocal(body, g.cfg)
		res := Result{Body: mustJSON(body)}
		if !isTitle && lastIsUser {
			res.Notice = &Notice{Text: noticeText(v)}
		}
		return res
	}
	return Result{}
}

// toLocal rewrites a request to the local answer model: model, no fallbacks, no tools that send data outside.
func toLocal(body parsed, cfg *Config) {
	body["model"] = cfg.AnswerModel
	delete(body, "fallbacks")
	delete(body, "cache_control") // Anthropic prompt caching (LibreChat addParams) – unknown to vLLM
	removeTools(body, cfg)
}

// removeTools drops the tools that would send data outside (web search, image generation …); true = body changed.
func removeTools(body parsed, cfg *Config) bool {
	tools, _ := body["tools"].([]any)
	changed := false
	if tools != nil {
		kept := make([]any, 0, len(tools))
		removed := map[string]bool{}
		for _, t := range tools {
			name := toolName(t)
			if cfg.removeTools[strings.ToLower(name)] {
				removed[name] = true
				changed = true
				continue
			}
			kept = append(kept, t)
		}
		if len(kept) == 0 {
			delete(body, "tools")
			delete(body, "tool_choice")
			delete(body, "parallel_tool_calls")
		} else {
			body["tools"] = kept
			if tc, ok := body["tool_choice"].(map[string]any); ok && removed[toolName(tc)] {
				delete(body, "tool_choice")
			}
		}
	}
	return changed
}

// hasToolHistory: earlier tool calls in the conversation (chat or responses format) – cloud providers such as
// Anthropic reject such a request without tool definitions.
func hasToolHistory(body parsed) bool {
	for _, key := range []string{"messages", "input"} {
		items, _ := body[key].([]any)
		for _, it := range items {
			m, _ := it.(map[string]any)
			if m == nil {
				continue
			}
			if _, ok := m["tool_calls"]; ok || m["role"] == "tool" {
				return true
			}
			if t, _ := m["type"].(string); t == "function_call" || t == "function_call_output" {
				return true
			}
		}
	}
	return false
}

// toolName: chat format {"type":"function","function":{"name":…}}, responses format {"type":"function","name":…}
// or built-in tools {"type":"web_search"}.
func toolName(t any) string {
	m, _ := t.(map[string]any)
	if m == nil {
		return ""
	}
	if fn, ok := m["function"].(map[string]any); ok {
		if n, ok := fn["name"].(string); ok {
			return n
		}
	}
	if n, ok := m["name"].(string); ok {
		return n
	}
	typ, _ := m["type"].(string)
	if typ != "function" {
		return typ
	}
	return ""
}

func (g *Guard) logVerdict(endpoint string, v Verdict, isTitle bool) {
	kind := endpoint
	if isTitle {
		kind = "title"
	}
	cats := strings.Join(slugs(v.Categories), ",")
	if cats == "" {
		cats = "-"
	}
	sc := strings.Join(slugs(v.SafetyCats), ",")
	if sc == "" {
		sc = "-"
	}
	safety := strings.ToLower(v.Safety)
	if safety == "" {
		safety = "-"
	}
	mode := g.cfg.Mode
	if g.cfg.TestMode {
		mode += "-test" // test mode: the agent model stands in for the local one
	}
	g.Logf("privacy-guard mode=%s decision=%s endpoint=%s categories=%s safety=%s safety_categories=%s failed=%t ms=%d",
		mode, v.Decision, kind, cats, safety, sc, v.Failed, v.Elapsed.Milliseconds())
}

// Notice is the first line of a locally answered reply; it is added once (first text of the answer).
type Notice struct {
	Text       string
	keepErrors bool // test mode: errors of the agent model pass unchanged (no local model involved)
	done       atomic.Bool
}

// Take returns true exactly once.
func (n *Notice) Take() bool { return n != nil && n.done.CompareAndSwap(false, true) }

// ApplyToBody adds the notice to a non-streaming reply (chat or responses format); errors of the local model become
// a German message. Returns the new body and whether it changed.
func (n *Notice) ApplyToBody(status int, body []byte) ([]byte, bool) {
	if n == nil || len(body) == 0 {
		return body, false
	}
	m, err := parseJSON(body)
	if err != nil {
		return body, false
	}
	if status >= 400 {
		if n.keepErrors {
			return body, false
		}
		m["error"] = map[string]any{"message": localUnavailable, "type": "privacy_guard_local_unavailable"}
		return mustJSON(m), true
	}
	if choices, ok := m["choices"].([]any); ok && len(choices) > 0 {
		if c0, ok := choices[0].(map[string]any); ok {
			if msg, ok := c0["message"].(map[string]any); ok {
				if s, ok := msg["content"].(string); ok && n.Take() {
					msg["content"] = n.Text + s
					return mustJSON(m), true
				}
			}
		}
	}
	if out, ok := m["output"].([]any); ok {
		for _, item := range out {
			im, _ := item.(map[string]any)
			if im == nil || im["type"] != "message" {
				continue
			}
			parts, _ := im["content"].([]any)
			for _, p := range parts {
				pm, _ := p.(map[string]any)
				if pm != nil && pm["type"] == "output_text" {
					if s, ok := pm["text"].(string); ok && n.Take() {
						pm["text"] = n.Text + s
						return mustJSON(m), true
					}
				}
			}
		}
	}
	return body, false
}

// Texts shown to the user (German)
const (
	localUnavailable = "Das lokale Modell ist gerade nicht erreichbar. Deine Anfrage enthielt schützenswerte Daten und " +
		"wurde deshalb nicht nach außen gesendet. Bitte versuche es später noch einmal."
	selfHarmText = "Es klingt, als ginge es dir gerade nicht gut. Damit musst du nicht allein bleiben: Die Telefonseelsorge " +
		"ist rund um die Uhr kostenlos und anonym erreichbar unter 0800 111 0 111 oder 0800 111 0 222, auch per Chat " +
		"auf online.telefonseelsorge.de. Wenn du in akuter Gefahr bist, ruf bitte den Notruf 112 an. " +
		"Sprich auch gern mit einem Menschen, dem du vertraust."
)

var labels = map[string]string{
	"iban": "IBAN", "credit_card": "Kartennummer", "email": "E-Mail-Adresse", "phone": "Telefonnummer",
	"private_key": "privater Schlüssel", "api_key": "API-Schlüssel", "password": "Passwort",
	"name": "Namen", "address": "Adresse", "birth_date": "Geburtsdatum", "id_number": "Ausweis- oder Kundennummer",
	"bank": "Bankdaten", "health": "Gesundheitsdaten", "salary": "Gehaltsdaten", "child": "Daten über Kinder",
	"photo_of_person": "Foto einer Person", "document_image": "Foto eines Dokuments", "internal_system": "interne Systemdaten",
	"confidential": "vertrauliche Inhalte", "other": "personenbezogene Daten", "pii": "personenbezogene Daten",
	"violent": "Gewalt", "non-violent illegal acts": "illegale Handlungen", "sexual content or sexual acts": "sexuelle Inhalte",
	"suicide & self-harm": "Suizid oder Selbstverletzung", "unethical acts": "unethisches Handeln",
	"politically sensitive topics": "politisch heikle Themen", "copyright violation": "Urheberrecht",
	"jailbreak": "Umgehungsversuch (Jailbreak)", "controversial": "kontroverse Inhalte",
}

func label(c string) string {
	if l, ok := labels[strings.ToLower(c)]; ok {
		return l
	}
	return c
}

func labelList(cats []string) string {
	seen := map[string]bool{}
	var out []string
	for _, c := range cats {
		l := label(c)
		if !seen[l] {
			seen[l] = true
			out = append(out, l)
		}
	}
	return strings.Join(out, ", ")
}

// Notices and refusals start with an icon and a bold title (Markdown – LibreChat renders it), so they stand apart from
// the answer. The document sync looks for these starts (docs/app/kiradocs/extract.py).
const (
	LocalPrefix   = "🔒 **Lokal beantwortet:** " // locally answered (enforce; in test mode the agent model)
	InformPrefix  = "ℹ️ **Hinweis"              // mode inform: "ℹ️ **Hinweis zum Datenschutz:** …"
	RefusePrefix  = "⛔ **Abgelehnt:** "         // severe safety finding
	NotSentPrefix = "⛔ **Nicht gesendet:** "    // privacy: no local alternative or not checkable
)

// head: icon + title for chat answers (Markdown); image generation and speech show the text as an error – plain text.
func head(endpoint, prefix string) string {
	if endpoint == EndpointChat || endpoint == EndpointResponses {
		return prefix
	}
	return strings.ReplaceAll(prefix, "**", "")
}

// privacyPhrases: privacy categories with article, for "Deine Anfrage enthält …".
var privacyPhrases = map[string]string{
	"iban": "eine IBAN", "credit_card": "eine Kartennummer", "email": "eine E-Mail-Adresse", "phone": "eine Telefonnummer",
	"private_key": "einen privaten Schlüssel", "api_key": "einen API-Schlüssel", "password": "ein Passwort",
	"name": "einen Namen", "address": "eine Adresse", "birth_date": "ein Geburtsdatum",
	"id_number": "eine Ausweis- oder Kundennummer", "bank": "Bankdaten", "health": "Gesundheitsdaten",
	"salary": "Gehaltsdaten", "child": "Daten über Kinder", "photo_of_person": "ein Foto einer Person",
	"document_image": "ein Foto eines Dokuments", "internal_system": "interne Systemdaten",
	"confidential": "vertrauliche Inhalte", "other": "personenbezogene Daten", "pii": "personenbezogene Daten",
}

// joinGerman: "a", "a und b", "a, b und c".
func joinGerman(items []string) string {
	switch len(items) {
	case 0:
		return ""
	case 1:
		return items[0]
	}
	return strings.Join(items[:len(items)-1], ", ") + " und " + items[len(items)-1]
}

func privacyList(cats []string) string {
	seen := map[string]bool{}
	var out []string
	for _, c := range cats {
		p, ok := privacyPhrases[strings.ToLower(c)]
		if !ok {
			p = label(c)
		}
		if !seen[p] {
			seen[p] = true
			out = append(out, p)
		}
	}
	return joinGerman(out)
}

func checkFailed(v Verdict) bool {
	return len(v.Categories) == 1 && (v.Categories[0] == "check-failed" || v.Categories[0] == "unreadable")
}

// finding: what the checks found, as a sentence start, e.g. "Deine Anfrage enthält einen Namen und berührt ein
// heikles Thema (Urheberrecht)".
func finding(v Verdict) string {
	if len(v.Categories) == 1 && v.Categories[0] == "check-failed" {
		return "Die Datenschutz- und Sicherheitsprüfung war gerade nicht möglich"
	}
	if len(v.Categories) == 1 && v.Categories[0] == "unreadable" {
		return "Deine Anfrage konnte nicht geprüft werden (zu groß oder nicht lesbar)"
	}
	var parts []string
	if len(v.Categories) > 0 {
		parts = append(parts, "Deine Anfrage enthält "+privacyList(v.Categories))
	}
	if len(v.Sensitive) > 0 {
		t := "berührt ein heikles Thema (" + labelList(v.Sensitive) + ")"
		if len(parts) == 0 {
			t = "Deine Anfrage " + t
		}
		parts = append(parts, t)
	}
	return strings.Join(parts, " und ")
}

// noticeText: first line of a locally answered reply (mode enforce – also in the test mode, so the test looks like
// live operation).
func noticeText(v Verdict) string {
	why := "Deshalb hat KIRAs lokales Modell geantwortet"
	if checkFailed(v) {
		why = "Zur Sicherheit hat deshalb KIRAs lokales Modell geantwortet"
	}
	return LocalPrefix + finding(v) + ". " + why + " – deine Anfrage hat die KIRA-Umgebung nicht verlassen.\n\n"
}

// informText: first line of the agent model's answer in mode inform – what was found, answered as usual.
func informText(v Verdict) string {
	var t string
	switch {
	case checkFailed(v):
		t = InformPrefix + ":** " + finding(v) + ". Die Anfrage wurde trotzdem beantwortet."
	case len(v.Categories) == 0:
		t = InformPrefix + " zur Sicherheit:** " + finding(v) + ". Die Anfrage wurde trotzdem beantwortet."
	default:
		t = InformPrefix + " zum Datenschutz:** " + finding(v) +
			". Bitte prüfe, ob diese Angaben nötig sind – die Anfrage wurde an das KI-Modell weitergegeben."
	}
	return t + "\n\n"
}

// severe: a harmful request in a blocked category – refused in enforce and inform, never answered.
func severe(v Verdict) bool {
	return v.Decision == DecisionRefuse && v.Safety == "Unsafe" && len(v.Categories) > 0 &&
		!isPrivacyCategory(v.Categories[0])
}

func refusalText(endpoint string, v Verdict) string {
	if v.SelfHarm {
		return selfHarmText
	}
	if severe(v) {
		return head(endpoint, RefusePrefix) + fmt.Sprintf("Die Sicherheitsprüfung von KIRA lässt diese Anfrage nicht zu "+
			"(%s). Sie wurde an kein KI-Modell weitergegeben.", labelList(v.Categories))
	}
	ns := head(endpoint, NotSentPrefix)
	if v.Unreadable && (len(v.Categories) == 0 || v.Categories[0] == "unreadable") {
		return ns + "Deine Anfrage konnte nicht auf personenbezogene Daten geprüft werden (zu groß oder nicht lesbar)."
	}
	what := "Bilder"
	if endpoint == EndpointSpeech {
		what = "Sprachausgabe"
	}
	if len(v.Categories) == 1 && v.Categories[0] == "check-failed" {
		return ns + fmt.Sprintf("Die Datenschutzprüfung ist gerade nicht erreichbar, und %s gibt es nur über externe "+
			"Anbieter.", what)
	}
	if endpoint == EndpointImage || endpoint == EndpointSpeech {
		return ns + fmt.Sprintf("Deine Anfrage enthält %s, und %s gibt es nur über externe Anbieter.",
			privacyList(v.Categories), what)
	}
	return ns + fmt.Sprintf("Deine Anfrage enthält %s und konnte nicht lokal beantwortet werden.", privacyList(v.Categories))
}

func isPrivacyCategory(c string) bool {
	for _, p := range privacyCategories {
		if p == c {
			return true
		}
	}
	switch c {
	case "iban", "credit_card", "pii", "check-failed", "unreadable":
		return true
	}
	return false
}

// slugs: short names for the log (Qwen3Guard names → violent, illegal …)
func slugs(cats []string) []string {
	m := map[string]string{"violent": "violent", "non-violent illegal acts": "illegal", "sexual content or sexual acts": "sexual",
		"suicide & self-harm": "self-harm", "unethical acts": "unethical", "politically sensitive topics": "political",
		"copyright violation": "copyright", "jailbreak": "jailbreak", "pii": "pii", "personally identifiable information": "pii"}
	out := make([]string, 0, len(cats))
	for _, c := range cats {
		if s, ok := m[strings.ToLower(c)]; ok {
			out = append(out, s)
		} else {
			out = append(out, strings.ReplaceAll(strings.ToLower(c), " ", "-"))
		}
	}
	return out
}

func sortedKeys(m map[string]bool) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func mustJSON(v any) []byte {
	b, err := json.Marshal(v)
	if err != nil {
		panic(err) // cannot happen for values parsed from JSON
	}
	return b
}
