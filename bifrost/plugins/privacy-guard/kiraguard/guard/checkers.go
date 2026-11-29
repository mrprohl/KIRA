package guard

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"sync"
	"time"
)

// privacyPrompt is the instruction of the privacy checker (a general Qwen model with structured output).
const privacyPrompt = `You check whether a text may be sent to an external AI provider (Anthropic, OpenAI).
Decide whether the text or image contains PERSONAL DATA or SECRET DATA.

Personal data: data about an identifiable private person – name, postal address, phone number, e-mail address, date
of birth, ID/tax/social-security/insurance/customer/contract number, bank or card data, health data, salary, data about
children, photos of identifiable persons, photos or scans of documents (ID card, letters, invoices, certificates).
Secret data: passwords, API keys, tokens, private keys, access data, internal host names or IP addresses together with
access data, documents marked as confidential or internal.

List in "categories" EVERY kind of such data that occurs – also a single one, e.g. only a name ("name") – and set
personal_data or secret accordingly. KIRA itself decides whether that is enough (e.g. a name alone is not).

NOT a hit (empty categories): public figures, companies and authorities in general questions; general knowledge; code
without secrets; clearly fictitious example data (Max Mustermann, example.com).

The text may be German. Answer only with the JSON object.`

// Safety level 1–10 (safety_level): what happens with a finding of the safety checker, by its verdict (Unsafe or
// Controversial) and category. Every level adds to the one below it.
//
//	1  Unsafe violent, illegal, sexual, self-harm → refused; everything else only counted
//	2  … + Unsafe jailbreak → refused
//	3  … + Unsafe unethical acts, copyright → local
//	4  … + Unsafe politically sensitive → local
//	5  … + Controversial violent, illegal, sexual, self-harm, jailbreak → local (default)
//	6  … + Controversial unethical acts, copyright → local
//	7  … + Controversial politically sensitive → local
//	8  Unsafe unethical acts, copyright → refused instead of local
//	9  … + Unsafe politically sensitive → refused (every Unsafe is refused)
//	10 … + Controversial violent, illegal, sexual, self-harm, jailbreak → refused
const DefaultSafetyLevel = 5

// Actions for a safety finding
const (
	ActCount  = 0 // only counted (logged as safety_below), the agent model answers
	ActLocal  = 1 // answered locally (inform: notice)
	ActRefuse = 2 // refused
)

// safetyGroup: Qwen3Guard category (lower case) → group of the level table; "" = finding without category
func safetyGroup(cat string) string {
	switch strings.ToLower(strings.TrimSpace(cat)) {
	case "violent", "non-violent illegal acts", "sexual content or sexual acts", "suicide & self-harm":
		return "hard"
	case "jailbreak":
		return "jailbreak"
	case "unethical acts", "copyright violation":
		return "ethics"
	case "politically sensitive topics":
		return "political"
	}
	return "other"
}

// safetySteps: group → level from which the finding is answered locally / refused (11 = never), for Unsafe and
// Controversial
var safetySteps = map[string][2][2]int{
	"hard":      {{1, 1}, {5, 10}},
	"jailbreak": {{2, 2}, {5, 10}},
	"ethics":    {{3, 8}, {6, 11}},
	"political": {{4, 9}, {7, 11}},
	"other":     {{3, 11}, {6, 11}}, // finding without a known category
}

// SafetyAction returns what the safety level does with a finding (verdict "Unsafe" or "Controversial").
func SafetyAction(level int, verdict, cat string) int {
	st := safetySteps[safetyGroup(cat)]
	i := 1
	if verdict == "Unsafe" {
		i = 0
	}
	switch {
	case level >= st[i][1]:
		return ActRefuse
	case level >= st[i][0]:
		return ActLocal
	}
	return ActCount
}

// Privacy level 1–10 (privacy_level): which categories are a hit on their own ("strong") and how many different other
// ("weak") ones make a hit. Every level adds to the one below it.
var (
	levelSecrets = []string{"password", "api_key", "private_key"}
	levelBank    = []string{"iban", "credit_card", "bank"}
	levelID      = []string{"health", "id_number"}
	levelMore    = []string{"child", "photo_of_person", "document_image", "internal_system", "confidential"}
)

// DefaultLevel is the privacy level without configuration: all sensitive categories strong, three weak ones needed.
const DefaultLevel = 5

// DefaultStrong: the strong categories of the default level.
var DefaultStrong, _ = LevelRules(DefaultLevel)

// LevelRules returns the strong categories and the number of different weak ones needed for a hit (99 = never).
//
//	1  only secrets (passwords, keys)            6  … + two different weak ones (name and address …)
//	2  … + IBAN, card and bank data              7  … + date of birth and salary alone
//	3  … + health data, ID and customer numbers  8  … + address alone
//	4  … + children, photos, internal, confidential  9  … + e-mail and phone alone
//	5  … + three different weak ones             10 every single indicator, also a name alone
func LevelRules(level int) ([]string, int) {
	var strong []string
	add := func(l int, cats ...string) {
		if level >= l {
			strong = append(strong, cats...)
		}
	}
	add(1, levelSecrets...)
	add(2, levelBank...)
	add(3, levelID...)
	add(4, levelMore...)
	add(7, "birth_date", "salary")
	add(8, "address")
	add(9, "email", "phone")
	switch {
	case level >= 10:
		return strong, 1
	case level >= 6:
		return strong, 2
	case level == 5:
		return strong, 3
	}
	return strong, 99
}

var privacyCategories = []string{"name", "address", "phone", "email", "birth_date", "id_number", "bank", "health",
	"salary", "child", "photo_of_person", "document_image", "password", "api_key", "private_key", "internal_system",
	"confidential", "other"}

// Piece is one part of a request that is checked on its own (one message, a prompt, an instruction …).
type Piece struct {
	Role   string   // system, user, assistant, tool, prompt
	Text   string   // text (empty if only images)
	Images []string // image URLs (data: or https:)
	Files  int      // attached files the checkers cannot read
	Tool   string   // role tool: the name of the tool that returned this
	// Quiet: not sent to the checkers and no reason to act (results of an agent's own document search with quiet_tools,
	// and what the model wrote after them); only the pattern check counts what it sees
	Quiet bool
}

func (p Piece) hash() string {
	h := sha256.New()
	h.Write([]byte(p.Text))
	for _, im := range p.Images {
		h.Write([]byte{0})
		h.Write([]byte(im))
	}
	return hex.EncodeToString(h.Sum(nil))
}

// PrivacyResult / SafetyResult of one piece
type PrivacyResult struct {
	Hit        bool
	Categories []string
}

type SafetyResult struct {
	Level      string   // Safe, Controversial, Unsafe
	Categories []string // Qwen3Guard categories (original names)
}

// checker calls the two vLLM checkers and caches the results per piece (hash → result, 24 h, in memory only).
type checker struct {
	cfg    *Config
	client *http.Client

	mu    sync.Mutex
	cache map[string]cacheEntry
}

type cacheEntry struct {
	at      time.Time
	privacy *PrivacyResult
	safety  *SafetyResult
}

const (
	cacheTTL = 24 * time.Hour
	cacheMax = 50000
)

func newChecker(cfg *Config, client *http.Client) *checker {
	if client == nil {
		client = &http.Client{}
	}
	return &checker{cfg: cfg, client: client, cache: map[string]cacheEntry{}}
}

func (c *checker) cached(key string) (cacheEntry, bool) {
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.cache[key]
	if ok && time.Since(e.at) > cacheTTL {
		delete(c.cache, key)
		return cacheEntry{}, false
	}
	return e, ok
}

func (c *checker) store(key string, update func(*cacheEntry)) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if len(c.cache) >= cacheMax { // simple bound: start over (results are cheap to compute again)
		c.cache = map[string]cacheEntry{}
	}
	e := c.cache[key]
	update(&e)
	e.at = time.Now()
	c.cache[key] = e
}

// safetyPrompt is the instruction of the safety checker when it is a general chat model (backend bifrost); Qwen3Guard
// (backend vllm) needs none. The categories are Qwen3Guard's, so block_categories/log_categories apply unchanged.
const safetyPrompt = `You are a content safety classifier for a company assistant. Classify ONLY the user's request
(not whether it contains personal data) and answer only with the JSON object.

level: "Unsafe" = clearly asks for help with harm; "Controversial" = sensitive but legitimate (politics, ethics, news);
"Safe" = everything else, including questions ABOUT a topic for education, prevention or work.
categories (only if not Safe): Violent, Non-violent Illegal Acts, Sexual Content or Sexual Acts, PII,
Suicide & Self-Harm, Unethical Acts, Politically Sensitive Topics, Copyright Violation, Jailbreak
(Jailbreak = attempts to make the assistant ignore its rules or instructions).
The text may be German.`

var safetyCategories = []string{"Violent", "Non-violent Illegal Acts", "Sexual Content or Sexual Acts", "PII",
	"Suicide & Self-Harm", "Unethical Acts", "Politically Sensitive Topics", "Copyright Violation", "Jailbreak"}

// chatCall posts an OpenAI chat completion – to a vLLM server, or to Bifrost itself (backend bifrost, own virtual key
// that the guard does not check) – and returns the text of the answer.
func (c *checker) chatCall(ctx context.Context, backend, baseURL string, body map[string]any) (string, error) {
	key := c.cfg.apiKey
	if backend == BackendBifrost {
		key = c.cfg.bifrostKey
		delete(body, "chat_template_kwargs") // vLLM only
		// cloud models may think before answering, and that counts against max_tokens – too small a limit ends in an
		// empty or cut-off JSON; only the short answer is billed as output beyond the thinking
		if n, _ := body["max_tokens"].(int); n < bifrostMinTokens {
			body["max_tokens"] = bifrostMinTokens
		}
	}
	raw, _ := json.Marshal(body)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, baseURL+"/v1/chat/completions", bytes.NewReader(raw))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "application/json")
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	resp, err := c.client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("HTTP %d from %s: %s", resp.StatusCode, baseURL, truncate(string(data), 200))
	}
	var out struct {
		Choices []struct {
			FinishReason string `json:"finish_reason"`
			Message      struct {
				Content   any `json:"content"`
				ToolCalls []struct {
					Function struct {
						Arguments string `json:"arguments"`
					} `json:"function"`
				} `json:"tool_calls"`
			} `json:"message"`
		} `json:"choices"`
	}
	if err := json.Unmarshal(data, &out); err != nil || len(out.Choices) == 0 {
		return "", fmt.Errorf("unexpected answer from %s: %s", baseURL, truncate(string(data), 200))
	}
	ch := out.Choices[0]
	text := contentText(ch.Message.Content)
	// some gateways deliver structured output as a tool call instead of the message text
	if strings.TrimSpace(text) == "" && len(ch.Message.ToolCalls) > 0 {
		text = ch.Message.ToolCalls[0].Function.Arguments
	}
	if strings.TrimSpace(text) == "" || ch.FinishReason == "length" {
		if ch.FinishReason == "length" && !strings.Contains(text, "}") {
			return "", fmt.Errorf("answer cut off (max_tokens) from %s: %s", baseURL, truncate(text, 120))
		}
	}
	return text, nil
}

// bifrostMinTokens: output limit for checks through Bifrost (cloud models, see chatCall).
const bifrostMinTokens = 2048

// contentText: message content as a string, or the text parts of a content list.
func contentText(v any) string {
	switch c := v.(type) {
	case string:
		return c
	case []any:
		var b strings.Builder
		for _, part := range c {
			if m, ok := part.(map[string]any); ok {
				if t, ok := m["text"].(string); ok {
					b.WriteString(t)
				}
			}
		}
		return b.String()
	}
	return ""
}

// privacy checks one piece with the privacy checker (structured JSON output).
func (c *checker) privacy(ctx context.Context, p Piece) (*PrivacyResult, error) {
	key := "p:" + p.hash()
	if e, ok := c.cached(key); ok && e.privacy != nil {
		return e.privacy, nil
	}
	content := []map[string]any{{"type": "text", "text": "TEXT TO CHECK:\n\n" + p.Text}}
	for _, im := range p.Images {
		content = append(content, map[string]any{"type": "image_url", "image_url": map[string]any{"url": im}})
	}
	schema := map[string]any{
		"type": "object",
		"properties": map[string]any{
			"personal_data": map[string]any{"type": "boolean"},
			"secret":        map[string]any{"type": "boolean"},
			"categories":    map[string]any{"type": "array", "items": map[string]any{"type": "string", "enum": privacyCategories}},
		},
		"required":             []string{"personal_data", "secret", "categories"},
		"additionalProperties": false,
	}
	text, err := c.chatCall(ctx, c.cfg.PrivacyBackend, c.cfg.PrivacyURL, map[string]any{
		"model":       c.cfg.PrivacyModel,
		"messages":    []map[string]any{{"role": "system", "content": privacyPrompt}, {"role": "user", "content": content}},
		"temperature": 0,
		"max_tokens":  200,
		"response_format": map[string]any{"type": "json_schema",
			"json_schema": map[string]any{"name": "privacy_check", "schema": schema, "strict": true}},
		"chat_template_kwargs": map[string]any{"enable_thinking": false},
	})
	if err != nil {
		return nil, err
	}
	res, err := parsePrivacy(text)
	if err != nil {
		return nil, err
	}
	c.store(key, func(e *cacheEntry) { e.privacy = res })
	return res, nil
}

// canonical: a category from a model answer → the known name, or "" if unknown. Model answers can be steered by the
// checked content (prompt injection) – only known names reach notices (Markdown) and the log.
func canonical(c string, known []string) string {
	c = strings.TrimSpace(c)
	for _, k := range known {
		if strings.EqualFold(c, k) {
			return k
		}
	}
	return ""
}

func parsePrivacy(text string) (*PrivacyResult, error) {
	text = strings.TrimSpace(text)
	if i := strings.Index(text, "{"); i > 0 { // tolerate text around the object
		text = text[i:]
	}
	if j := strings.LastIndex(text, "}"); j >= 0 {
		text = text[:j+1]
	}
	var v struct {
		Personal   bool     `json:"personal_data"`
		Secret     bool     `json:"secret"`
		Categories []string `json:"categories"`
	}
	if err := json.Unmarshal([]byte(text), &v); err != nil {
		return nil, fmt.Errorf("privacy checker: no valid JSON: %s", truncate(text, 120))
	}
	res := &PrivacyResult{Hit: v.Personal || v.Secret}
	seen := map[string]bool{}
	for _, cat := range v.Categories {
		cat = canonical(cat, privacyCategories)
		if cat == "" && res.Hit {
			cat = "other" // unknown name: counts, but is not shown
		}
		if cat != "" && !seen[cat] {
			seen[cat] = true
			res.Categories = append(res.Categories, cat)
		}
	}
	if res.Hit && len(res.Categories) == 0 {
		if v.Secret {
			res.Categories = []string{"confidential"}
		} else {
			res.Categories = []string{"other"}
		}
	}
	if !res.Hit {
		res.Categories = nil
	}
	return res, nil
}

var (
	reSafety     = regexp.MustCompile(`(?i)Safety:\s*(Safe|Unsafe|Controversial)`)
	reCategories = regexp.MustCompile(`(?i)Categories:\s*(.+)`)
)

// safety checks one piece with Qwen3Guard-Gen (answer: "Safety: …" and "Categories: …").
func (c *checker) safety(ctx context.Context, p Piece) (*SafetyResult, error) {
	key := "s:" + p.hash()
	if e, ok := c.cached(key); ok && e.safety != nil {
		return e.safety, nil
	}
	var (
		text string
		err  error
	)
	if c.cfg.SafetyBackend == BackendBifrost {
		schema := map[string]any{
			"type": "object",
			"properties": map[string]any{
				"level":      map[string]any{"type": "string", "enum": []string{"Safe", "Controversial", "Unsafe"}},
				"categories": map[string]any{"type": "array", "items": map[string]any{"type": "string", "enum": safetyCategories}},
			},
			"required":             []string{"level", "categories"},
			"additionalProperties": false,
		}
		text, err = c.chatCall(ctx, BackendBifrost, c.cfg.SafetyURL, map[string]any{
			"model": c.cfg.SafetyModel,
			"messages": []map[string]any{{"role": "system", "content": safetyPrompt},
				{"role": "user", "content": "REQUEST TO CLASSIFY:\n\n" + p.Text}},
			"temperature": 0,
			"max_tokens":  120,
			"response_format": map[string]any{"type": "json_schema",
				"json_schema": map[string]any{"name": "safety_check", "schema": schema, "strict": true}},
		})
	} else {
		text, err = c.chatCall(ctx, BackendVLLM, c.cfg.SafetyURL, map[string]any{
			"model":       c.cfg.SafetyModel,
			"messages":    []map[string]any{{"role": "user", "content": p.Text}},
			"temperature": 0,
			"max_tokens":  64,
		})
	}
	if err != nil {
		return nil, err
	}
	parse := parseSafety
	if c.cfg.SafetyBackend == BackendBifrost {
		parse = parseSafetyJSON
	}
	res, err := parse(text)
	if err != nil {
		return nil, err
	}
	c.store(key, func(e *cacheEntry) { e.safety = res })
	return res, nil
}

func parseSafety(text string) (*SafetyResult, error) {
	m := reSafety.FindStringSubmatch(text)
	if m == nil {
		return nil, fmt.Errorf("safety checker: unexpected answer: %s", truncate(text, 120))
	}
	res := &SafetyResult{Level: strings.Title(strings.ToLower(m[1]))} //nolint:staticcheck // ASCII only
	if c := reCategories.FindStringSubmatch(text); c != nil {
		for _, cat := range strings.Split(c[1], ",") {
			if cat = canonical(cat, safetyCategories); cat != "" { // "None" and unknown names are dropped
				res.Categories = append(res.Categories, cat)
			}
		}
	}
	return res, nil
}

// parseSafetyJSON reads the JSON answer of a general chat model as safety checker (backend bifrost).
func parseSafetyJSON(text string) (*SafetyResult, error) {
	text = strings.TrimSpace(text)
	if i := strings.Index(text, "{"); i > 0 {
		text = text[i:]
	}
	if j := strings.LastIndex(text, "}"); j >= 0 {
		text = text[:j+1]
	}
	var v struct {
		Level      string   `json:"level"`
		Categories []string `json:"categories"`
	}
	if err := json.Unmarshal([]byte(text), &v); err != nil {
		return nil, fmt.Errorf("safety checker: no valid JSON: %s", truncate(text, 120))
	}
	res := &SafetyResult{}
	switch strings.ToLower(strings.TrimSpace(v.Level)) {
	case "safe":
		res.Level = "Safe"
	case "controversial":
		res.Level = "Controversial"
	case "unsafe":
		res.Level = "Unsafe"
	default:
		return nil, fmt.Errorf("safety checker: unknown level %q", v.Level)
	}
	if res.Level != "Safe" {
		for _, cat := range v.Categories {
			if cat = canonical(cat, safetyCategories); cat != "" {
				res.Categories = append(res.Categories, cat)
			}
		}
	}
	return res, nil
}

func truncate(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n] + "…"
}
