// Package guard is the logic of the KIRA privacy guard: it checks a request that is about to leave the house
// (pattern check, privacy checker, safety checker on vLLM), decides (refuse / answer locally / external) and
// rewrites the request or builds the reply. It only uses the standard library, so it can be tested without Bifrost;
// the Bifrost adapter is ../main.go.
package guard

import (
	"encoding/json"
	"fmt"
	"sort"
	"strings"
	"time"
)

// Backends of the two checkers
const (
	BackendVLLM    = "vllm"    // own vLLM server (privacy_url / safety_url), served model name (kira-privacy …)
	BackendBifrost = "bifrost" // a model via Bifrost itself (e.g. anthropic/claude-haiku-5-5, azure/<deployment>) – test mode
)

// Modes
const (
	ModeObserve = "observe" // decide and log, change nothing (checks run in the background)
	ModeEnforce = "enforce" // refuse / answer locally
	ModeInform  = "inform"  // safety findings the strictness refuses are refused; otherwise the agent model answers and the user gets a notice
)

// Config is the plugin configuration from bifrost.json ("plugins" → "config"); secrets come from the environment.
type Config struct {
	Mode           string   `json:"mode"`
	PrivacyURL     string   `json:"privacy_url"`      // vLLM base URL of the privacy checker, e.g. http://10.0.0.50:8101
	PrivacyModel   string   `json:"privacy_model"`    // served model name, e.g. kira-privacy
	SafetyURL      string   `json:"safety_url"`       // vLLM base URL of the safety checker (Qwen3Guard-Gen)
	SafetyModel    string   `json:"safety_model"`     // served model name, e.g. kira-safety
	AnswerModel    string   `json:"answer_model"`     // Bifrost model ID for local answers, e.g. vllm/kira-answer
	TitleAlias     string   `json:"title_alias"`      // model name LibreChat uses for titles, e.g. kira/title
	TitleModel     string   `json:"title_model"`      // external title model, e.g. anthropic/claude-haiku-5-5
	APIKeyEnv      string   `json:"api_key_env"`      // environment variable with the vLLM API key
	GuardedKeyEnvs []string `json:"guarded_key_envs"` // environment variables with the virtual keys that are checked
	TimeoutSeconds int      `json:"timeout_seconds"`
	// safety findings: what is refused, answered locally or only counted is set by safety_level 1–10 (SafetyAction,
	// default 5); block_categories and log_categories override it (expert setting)
	SafetyLevel     int      `json:"safety_level"`
	BlockCategories []string `json:"block_categories"` // override: Unsafe in these categories is refused, in no other
	LogCategories   []string `json:"log_categories"`   // override: findings in these categories are only counted (unless refused)
	// personal data: a hit needs one strong indicator (e.g. IBAN, health data, password) or a number of different weak
	// ones (name, address, e-mail, phone …) – set by privacy_level 1–10 (LevelRules, default 5: three weak ones, a name
	// alone is no hit); privacy_min_indicators and privacy_strong override the level
	PrivacyLevel   int             `json:"privacy_level"`
	PrivacyMin     int             `json:"privacy_min_indicators"`
	PrivacyStrong  []string        `json:"privacy_strong"`
	RemoveTools    []string        `json:"remove_tools"`    // tools removed from locally answered requests
	Concurrency    int             `json:"concurrency"`     // parallel checker calls per request
	MaxChunkChars  int             `json:"max_chunk_chars"` // text per checker call
	PrivacyBackend string          `json:"privacy_backend"` // vllm (default) or bifrost
	SafetyBackend  string          `json:"safety_backend"`  // vllm (Qwen3Guard-Gen, default) or bifrost (any chat model, JSON answer)
	BifrostURL     string          `json:"bifrost_url"`     // Bifrost itself for backend bifrost (default http://127.0.0.1:8080)
	BifrostKeyEnv  string          `json:"bifrost_key_env"` // environment variable with the virtual key of the checks (default VK_GUARD)
	Language       string          `json:"language"`        // language of the texts users see: de (default) or en (messages/<language>.json)
	MessagesJSON   json.RawMessage `json:"messages"`        // own texts replacing single entries of that file (optional)
	// instructions of the fixed agents, written by the administrator (agents/NN-name.md): not checked where they appear
	// in the system prompt of a request – names in them are there on purpose. Everything else in the request is.
	TrustedPrompts []string `json:"trusted_prompts"`
	// tools whose results are not checked: the document search of the agents whose documents are not to be checked
	// ("dokumente_suchen" also matches "dokumente_suchen_mcp_<server>") – the administrator put the documents into the
	// agent's folder on purpose. Agents with checked documents use tools of another name (docs-search). Empty: tool
	// results count like everything else.
	QuietTools []string `json:"quiet_tools"`
	TestMode   bool     `json:"test_mode"` // test mode: checks by external models, answers like live operation – only where live operation answers locally the agent model answers (same notice)

	apiKey      string
	bifrostKey  string
	guardedKeys map[string]bool
	timeout     time.Duration
	block, log  map[string]bool
	strong      map[string]bool
	removeTools map[string]bool
	trusted     []string // TrustedPrompts with single spaces, longest first
	msg         *Messages
}

// ParseConfig reads the configuration (JSON) and resolves the secrets with getenv.
func ParseConfig(raw []byte, getenv func(string) string) (*Config, error) {
	c := &Config{}
	if len(raw) > 0 && string(raw) != "null" {
		if err := json.Unmarshal(raw, c); err != nil {
			return nil, fmt.Errorf("privacy-guard: invalid configuration: %w", err)
		}
	}
	if c.Mode == "" {
		c.Mode = ModeObserve
	}
	if c.Mode != ModeObserve && c.Mode != ModeEnforce && c.Mode != ModeInform {
		return nil, fmt.Errorf("privacy-guard: mode must be %q, %q or %q, not %q", ModeObserve, ModeEnforce, ModeInform, c.Mode)
	}
	if c.PrivacyBackend == "" {
		c.PrivacyBackend = BackendVLLM
	}
	if c.SafetyBackend == "" {
		c.SafetyBackend = BackendVLLM
	}
	for name, b := range map[string]string{"privacy_backend": c.PrivacyBackend, "safety_backend": c.SafetyBackend} {
		if b != BackendVLLM && b != BackendBifrost {
			return nil, fmt.Errorf("privacy-guard: %s must be %q or %q, not %q", name, BackendVLLM, BackendBifrost, b)
		}
	}
	if c.BifrostURL == "" {
		c.BifrostURL = "http://127.0.0.1:8080"
	}
	if c.BifrostKeyEnv == "" {
		c.BifrostKeyEnv = "VK_GUARD"
	}
	if c.PrivacyBackend == BackendBifrost {
		c.PrivacyURL = c.BifrostURL
	}
	if c.SafetyBackend == BackendBifrost {
		c.SafetyURL = c.BifrostURL
	}
	for name, v := range map[string]string{"privacy_url": c.PrivacyURL, "safety_url": c.SafetyURL, "answer_model": c.AnswerModel} {
		if v == "" && !(name == "answer_model" && c.TestMode) { // test mode answers nothing locally
			return nil, fmt.Errorf("privacy-guard: %s is missing", name)
		}
	}
	c.PrivacyURL = strings.TrimRight(c.PrivacyURL, "/")
	c.SafetyURL = strings.TrimRight(c.SafetyURL, "/")
	if c.PrivacyModel == "" {
		c.PrivacyModel = "kira-privacy"
	}
	if c.SafetyModel == "" {
		c.SafetyModel = "kira-safety"
	}
	if c.APIKeyEnv == "" {
		c.APIKeyEnv = "VLLM_API_KEY"
	}
	c.apiKey = getenv(c.APIKeyEnv)
	c.bifrostKey = strings.TrimSpace(getenv(c.BifrostKeyEnv))
	if (c.PrivacyBackend == BackendBifrost || c.SafetyBackend == BackendBifrost) && c.bifrostKey == "" {
		return nil, fmt.Errorf("privacy-guard: backend bifrost needs the virtual key in %s", c.BifrostKeyEnv)
	}
	if len(c.GuardedKeyEnvs) == 0 {
		c.GuardedKeyEnvs = []string{"VK_LIBRECHAT"}
	}
	c.guardedKeys = map[string]bool{}
	for _, env := range c.GuardedKeyEnvs {
		if v := strings.TrimSpace(getenv(env)); v != "" {
			c.guardedKeys[v] = true
		}
	}
	if len(c.guardedKeys) == 0 {
		return nil, fmt.Errorf("privacy-guard: none of %v is set – no virtual key to check", c.GuardedKeyEnvs)
	}
	if c.guardedKeys[c.bifrostKey] {
		return nil, fmt.Errorf("privacy-guard: the key of the checks (%s) must not be one of the checked keys", c.BifrostKeyEnv)
	}
	if c.TimeoutSeconds <= 0 {
		c.TimeoutSeconds = 8
	}
	c.timeout = time.Duration(c.TimeoutSeconds) * time.Second
	if c.SafetyLevel == 0 {
		c.SafetyLevel = DefaultSafetyLevel
	}
	if c.SafetyLevel < 1 || c.SafetyLevel > 10 {
		return nil, fmt.Errorf("privacy-guard: safety_level must be 1–10, not %d", c.SafetyLevel)
	}
	if len(c.BlockCategories) > 0 {
		c.block = lowerSet(c.BlockCategories)
	}
	c.log = lowerSet(c.LogCategories)
	if c.PrivacyLevel == 0 {
		c.PrivacyLevel = DefaultLevel
	}
	if c.PrivacyLevel < 1 || c.PrivacyLevel > 10 {
		return nil, fmt.Errorf("privacy-guard: privacy_level must be 1–10, not %d", c.PrivacyLevel)
	}
	lvlStrong, lvlMin := LevelRules(c.PrivacyLevel)
	if c.PrivacyMin <= 0 {
		c.PrivacyMin = lvlMin
	}
	if c.PrivacyStrong == nil {
		c.PrivacyStrong = lvlStrong
	}
	c.strong = lowerSet(c.PrivacyStrong)
	if c.RemoveTools == nil {
		c.RemoveTools = []string{"web_search", "image_gen_oai", "image_edit_oai", "dalle", "flux", "stable-diffusion", "image_generation"}
	}
	c.removeTools = lowerSet(c.RemoveTools)
	for _, p := range c.TrustedPrompts {
		// very short texts are left out: they could match by chance and say nothing about an agent
		if s := oneSpace(p); len(s) >= trustedMinChars {
			c.trusted = append(c.trusted, s)
		}
	}
	sort.SliceStable(c.trusted, func(i, j int) bool { return len(c.trusted[i]) > len(c.trusted[j]) })
	msg, err := LoadMessages(c.Language, c.MessagesJSON)
	if err != nil {
		return nil, err
	}
	c.msg = msg
	if c.Concurrency <= 0 {
		c.Concurrency = 8
	}
	if c.MaxChunkChars <= 0 {
		c.MaxChunkChars = 8000
	}
	return c, nil
}

func lowerSet(list []string) map[string]bool {
	m := make(map[string]bool, len(list))
	for _, s := range list {
		m[strings.ToLower(strings.TrimSpace(s))] = true
	}
	return m
}

// safetyAction: the action of the strictness for a finding, with the expert overrides block_categories (Unsafe in
// these is refused, in no other) and log_categories (only counted unless refused).
func (c *Config) safetyAction(verdict, cat string) int {
	a := SafetyAction(c.SafetyLevel, verdict, cat)
	lc := strings.ToLower(strings.TrimSpace(cat))
	if c.block != nil && verdict == "Unsafe" {
		if c.block[lc] {
			return ActRefuse
		}
		if a == ActRefuse {
			a = ActLocal
		}
	}
	if a != ActRefuse && c.log[lc] {
		return ActCount
	}
	return a
}

// isQuietTool: a tool of quiet_tools, by its name or as an MCP tool of any server ("<tool>_mcp_<server>").
func (c *Config) isQuietTool(name string) bool {
	if name == "" {
		return false
	}
	for _, t := range c.QuietTools {
		if t != "" && (name == t || strings.HasPrefix(name, t+"_mcp_")) {
			return true
		}
	}
	return false
}

const trustedMinChars = 40

// oneSpace: every run of white space as one space (LibreChat and the files on the server need not agree on line
// breaks and indentation).
func oneSpace(s string) string { return strings.Join(strings.Fields(s), " ") }

// withoutTrusted returns the system prompt without the instructions of the fixed agents (trusted_prompts); what is
// left – additions by LibreChat, text of attached files, instructions of an own agent – is checked as before.
func (c *Config) withoutTrusted(text string) string {
	if len(c.trusted) == 0 || text == "" {
		return text
	}
	s, changed := oneSpace(text), false
	for _, p := range c.trusted {
		if strings.Contains(s, p) {
			s, changed = strings.ReplaceAll(s, p, " "), true
		}
	}
	if !changed {
		return text
	}
	return strings.TrimSpace(s)
}

// isLocalModel: a model of the provider that serves the local answer model (answer_model "vllm/kira-answer" → every
// "vllm/…") – such a request stays in the KIRA environment whatever the guard decides.
func (c *Config) isLocalModel(model string) bool {
	i := strings.Index(c.AnswerModel, "/")
	return i > 0 && strings.HasPrefix(model, c.AnswerModel[:i+1])
}

// Guarded reports whether requests with this virtual key are checked.
func (c *Config) Guarded(key string) bool { return key != "" && c.guardedKeys[key] }
