package guard

import (
	"context"
	"encoding/json"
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
	DecisionLocal    = "local"    // personal/secret data, safety finding the strictness answers locally, or check failed: local answer model
	DecisionRefuse   = "refuse"   // safety finding the strictness refuses, or no local alternative (images, speech, unreadable)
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
	Decision    string
	Categories  []string // privacy categories (slugs) or safety category of a refusal
	Sensitive   []string // safety finding answered locally by the strictness (safety_level), not refused
	Safety      string   // Safe / Controversial / Unsafe / "" (not checked)
	SafetyCats  []string
	Failed      bool // a checker failed – fail-closed
	Unreadable  bool // content the checkers cannot read (body missing, attached files)
	SelfHarm    bool
	Below       []string // privacy indicators below the threshold (one weak indicator) – only logged
	Docs        []string // patterns found in quiet pieces (an agent's own documents) – only logged
	SafetyBelow []string // safety findings below the strictness (safety_level) – only logged
	Elapsed     time.Duration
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
	localAgent := false // the request already goes to a local model (an agent that answers locally)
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
				localAgent = g.cfg.isLocalModel(body.str("model"))
				pieces, lastIsUser = extract(endpoint, body)
				// the instructions the administrator gave a fixed agent are not a finding
				kept := pieces[:0]
				for _, p := range pieces {
					if p.Role == "system" || p.Role == "developer" {
						p.Text = g.cfg.withoutTrusted(p.Text)
						if p.Text == "" && len(p.Images) == 0 && p.Files == 0 {
							continue
						}
					}
					kept = append(kept, p)
				}
				pieces = kept
				// results of an agent's document search that is not to be checked (quiet_tools), and what the model
				// wrote once it had them: not sent to the checkers, no reason to act – the model's text adds nothing
				// that was not checked before or is exempt
				seen := false
				for i := range pieces {
					switch p := &pieces[i]; {
					case p.Role == "tool" && g.cfg.isQuietTool(p.Tool):
						p.Quiet, seen = true, true
					case seen && p.Role == "assistant":
						p.Quiet = true
					}
				}
			}
		}
	}

	finish := func(v Verdict) Result {
		g.logVerdict(endpoint, v, isTitle)
		if g.cfg.Mode == ModeObserve {
			return Result{}
		}
		if localAgent {
			return g.actLocal(endpoint, body, v, isTitle, lastIsUser)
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
	quiet := map[string]bool{} // patterns (IBAN, e-mail …) in quiet pieces: counted, not acted on
	var all []Piece
	for _, p := range pieces {
		if p.Files > 0 {
			v.Unreadable = true
		}
		for _, c := range Patterns(p.Text) {
			if p.Quiet {
				quiet[c] = true
			} else {
				cats[c] = true
			}
		}
		if p.Quiet {
			continue // not sent to the checkers; the pattern check above (no model) still counts what it sees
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
			for _, c := range r.Categories { // every indicator counts – whether it is enough is decided below
				cats[c] = true
			}
		}(j)
	}
	wg.Wait()

	v.Safety = []string{"Safe", "Controversial", "Unsafe"}[safetyLevel]
	if !hasJobsOf(jobs, true) {
		v.Safety = ""
	}
	v.SafetyCats = sortedKeys(safetyCats)
	v.Docs = sortedKeys(quiet)
	v.Elapsed = g.now().Sub(start)

	// safety findings by strictness (safety_level): refuse, answer locally or only count. Qwen3Guard also recognises
	// personal data (category PII) – that counts as a privacy indicator.
	var blocked []string
	if safetyLevel > 0 {
		verdict := v.Safety
		findings := v.SafetyCats
		if len(findings) == 0 {
			findings = []string{""} // finding without category
		}
		for _, c := range findings {
			if isPII(c) {
				cats["pii"] = true
				continue
			}
			label := c
			if label == "" {
				label = "controversial"
			}
			switch g.cfg.safetyAction(verdict, c) {
			case ActRefuse:
				blocked = append(blocked, label)
				if isSelfHarm(c) {
					v.SelfHarm = true
				}
			case ActLocal:
				v.Sensitive = append(v.Sensitive, label)
			default:
				v.SafetyBelow = append(v.SafetyBelow, label)
			}
		}
	}
	if len(blocked) > 0 {
		v.Decision = DecisionRefuse
		v.Categories = blocked
		v.Sensitive = nil
		return v
	}
	// one strong indicator, or privacy_min_indicators different weak ones (a fictitious name alone is no hit)
	strong, weak := 0, 0
	for c := range cats {
		if g.cfg.strong[strings.ToLower(c)] {
			strong++
		} else {
			weak++
		}
	}
	if strong == 0 && weak < g.cfg.PrivacyMin {
		v.Below = sortedKeys(cats) // counted in the log, not acted on
		cats = map[string]bool{}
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
	// images and speech have no local alternative: refuse instead of answering locally – a safety finding the
	// strictness answers locally is not refused there (it is only counted)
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
		// inform: safety findings the strictness refuses are refused as in enforce – everything else goes unchanged
		// to the agent model, the user only learns what was found
		if severe(v) {
			return Result{Response: refusal(endpoint, body, g.cfg.msg.refusalText(endpoint, v))}
		}
		if v.Decision == DecisionExternal || isTitle || (body != nil && !lastIsUser) ||
			endpoint == EndpointImage || endpoint == EndpointSpeech {
			return Result{}
		}
		return Result{Notice: &Notice{Text: g.cfg.msg.informText(v), keepErrors: true}}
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
			res.Notice = &Notice{Text: g.cfg.msg.noticeText(v), keepErrors: true}
		}
		return res
	}
	switch v.Decision {
	case DecisionRefuse:
		return Result{Response: refusal(endpoint, body, g.cfg.msg.refusalText(endpoint, v))}
	case DecisionLocal:
		if body == nil { // cannot happen (unreadable → refuse), defensive
			return Result{Response: refusal(endpoint, body, g.cfg.msg.refusalText(endpoint, v))}
		}
		toLocal(body, g.cfg)
		res := Result{Body: mustJSON(body)}
		if !isTitle && lastIsUser {
			res.Notice = &Notice{Text: g.cfg.msg.noticeText(v), errText: g.cfg.msg.LocalUnavailable}
		}
		return res
	}
	return Result{}
}

// actLocal: the action for a request that goes to a local model anyway (an agent that answers locally, e.g. with
// CONFIDENTIAL=true). Nothing leaves the KIRA environment, so there is nothing to redirect and no privacy notice:
// safety findings the strictness refuses are refused as for every agent; with a finding the tools that would send
// data outside (web search …) are removed in enforce, and only then the user gets a notice.
func (g *Guard) actLocal(endpoint string, body parsed, v Verdict, isTitle, lastIsUser bool) Result {
	if severe(v) || (v.Decision == DecisionRefuse && g.cfg.Mode != ModeInform) {
		return Result{Response: refusal(endpoint, body, g.cfg.msg.refusalText(endpoint, v))}
	}
	if v.Decision != DecisionLocal || body == nil {
		return Result{}
	}
	say := !isTitle && lastIsUser
	if g.cfg.Mode == ModeInform {
		// inform changes nothing; a sensitive topic is still named, without the sentence about a cloud provider
		if say && len(v.Sensitive) > 0 {
			return Result{Notice: &Notice{Text: g.cfg.msg.localAgentText(g.cfg.msg.InformSafetyLocal, v), keepErrors: true}}
		}
		return Result{}
	}
	// enforce (also in the test mode): keep the agent's model, no way out through fallbacks or tools
	_, hadFallbacks := body["fallbacks"]
	delete(body, "fallbacks")
	orig := body["tools"]
	removed := removeTools(body, g.cfg)
	if removed && body["tools"] == nil && hasToolHistory(body) {
		// no tool left, but earlier tool calls: keep the definitions, forbid every tool call
		body["tools"] = orig
		body["tool_choice"] = "none"
	}
	if !removed && !hadFallbacks {
		return Result{}
	}
	res := Result{Body: mustJSON(body)}
	if removed && say {
		res.Notice = &Notice{Text: g.cfg.msg.localAgentText(g.cfg.msg.LocalAgentTools, v), keepErrors: true}
	}
	return res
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
	below := strings.Join(slugs(v.Below), ",")
	if below == "" {
		below = "-"
	}
	sbelow := strings.Join(slugs(v.SafetyBelow), ",")
	if sbelow == "" {
		sbelow = "-"
	}
	docs := strings.Join(slugs(v.Docs), ",")
	if docs == "" {
		docs = "-"
	}
	g.Logf("privacy-guard mode=%s decision=%s endpoint=%s categories=%s below=%s safety=%s safety_categories=%s safety_below=%s docs=%s failed=%t ms=%d",
		mode, v.Decision, kind, cats, below, safety, sc, sbelow, docs, v.Failed, v.Elapsed.Milliseconds())
}

// Notice is the first line of a locally answered reply; it is added once (first text of the answer).
type Notice struct {
	Text       string
	keepErrors bool   // test mode: errors of the agent model pass unchanged (no local model involved)
	errText    string // error message when the local model fails
	done       atomic.Bool
}

// ErrText: message for a failed local answer.
func (n *Notice) ErrText() string {
	if n.errText != "" {
		return n.errText
	}
	return "The local model is currently unavailable."
}

// Take returns true exactly once.
func (n *Notice) Take() bool { return n != nil && n.done.CompareAndSwap(false, true) }

// ApplyToBody adds the notice to a non-streaming reply (chat or responses format); errors of the local model become
// the configured message (local_unavailable). Returns the new body and whether it changed.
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
		m["error"] = map[string]any{"message": n.ErrText(), "type": "privacy_guard_local_unavailable"}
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

func checkFailed(v Verdict) bool {
	return len(v.Categories) == 1 && (v.Categories[0] == "check-failed" || v.Categories[0] == "unreadable")
}

// severe: a safety finding the strictness refuses – refused in enforce and inform, never answered.
func severe(v Verdict) bool {
	return v.Decision == DecisionRefuse && (v.Safety == "Unsafe" || v.Safety == "Controversial") &&
		len(v.Categories) > 0 && !isPrivacyCategory(v.Categories[0])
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
