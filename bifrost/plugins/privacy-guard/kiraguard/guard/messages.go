package guard

import (
	"embed"
	"encoding/json"
	"fmt"
	"strings"
)

// The texts users see live in messages/<language>.json (embedded into the plugin). The configuration chooses the
// language ("language": "de" or "en") and may replace single texts ("messages": {…} – same keys; "data" and
// "categories" are merged entry by entry).
//
//go:embed messages/*.json
var messageFiles embed.FS

// Languages that have a text file.
var Languages = []string{"de", "en"}

// Messages are the user-facing texts of one language.
type Messages struct {
	LocalNotice            string            `json:"local_notice"`
	LocalNoticeCheckFailed string            `json:"local_notice_check_failed"`
	InformPrivacy          string            `json:"inform_privacy"`
	InformSafety           string            `json:"inform_safety"`
	InformCheckFailed      string            `json:"inform_check_failed"`
	InformSafetyLocal      string            `json:"inform_safety_local"` // agents that answer with a local model
	LocalAgentTools        string            `json:"local_agent_tools"`
	RefusedSevere          string            `json:"refused_severe"`
	NotSentUnreadable      string            `json:"not_sent_unreadable"`
	NotSentCheckFailed     string            `json:"not_sent_check_failed"`
	NotSentExternalOnly    string            `json:"not_sent_external_only"`
	NotSentNoLocal         string            `json:"not_sent_no_local"`
	LocalUnavailable       string            `json:"local_unavailable"`
	SelfHarm               string            `json:"self_harm"`
	FindingContains        string            `json:"finding_contains"`
	FindingSensitive       string            `json:"finding_sensitive"`
	FindingAlsoSensitive   string            `json:"finding_also_sensitive"`
	FindingCheckFailed     string            `json:"finding_check_failed"`
	FindingUnreadable      string            `json:"finding_unreadable"`
	And                    string            `json:"and"`
	WhatImages             string            `json:"what_images"`
	WhatSpeech             string            `json:"what_speech"`
	Data                   map[string]string `json:"data"`       // privacy categories with article ("einen Namen")
	Categories             map[string]string `json:"categories"` // safety categories ("Gewalt")
}

// LoadMessages returns the texts of a language, with the overrides (JSON object, may be empty) applied.
func LoadMessages(lang string, override json.RawMessage) (*Messages, error) {
	if lang == "" {
		lang = "de"
	}
	raw, err := messageFiles.ReadFile("messages/" + lang + ".json")
	if err != nil {
		return nil, fmt.Errorf("privacy-guard: language must be one of %v, not %q", Languages, lang)
	}
	m := &Messages{}
	if err := json.Unmarshal(raw, m); err != nil {
		return nil, fmt.Errorf("privacy-guard: messages/%s.json: %w", lang, err)
	}
	if len(override) > 0 && string(override) != "null" {
		data, cats := m.Data, m.Categories
		m.Data, m.Categories = nil, nil
		if err := json.Unmarshal(override, m); err != nil {
			return nil, fmt.Errorf("privacy-guard: messages (own texts): %w", err)
		}
		for k, v := range m.Data { // merge instead of replace
			data[strings.ToLower(k)] = v
		}
		for k, v := range m.Categories {
			cats[strings.ToLower(k)] = v
		}
		m.Data, m.Categories = data, cats
	}
	for name, s := range map[string]string{"local_notice": m.LocalNotice, "inform_privacy": m.InformPrivacy,
		"inform_safety_local": m.InformSafetyLocal, "local_agent_tools": m.LocalAgentTools,
		"refused_severe": m.RefusedSevere, "self_harm": m.SelfHarm, "finding_contains": m.FindingContains, "and": m.And} {
		if strings.TrimSpace(s) == "" {
			return nil, fmt.Errorf("privacy-guard: text %q is empty", name)
		}
	}
	return m, nil
}

// fill replaces {key} placeholders.
func fill(t string, kv ...string) string {
	return strings.NewReplacer(kv...).Replace(t)
}

// join: "a", "a und b", "a, b und c".
func (m *Messages) join(items []string) string {
	switch len(items) {
	case 0:
		return ""
	case 1:
		return items[0]
	}
	return strings.Join(items[:len(items)-1], ", ") + " " + m.And + " " + items[len(items)-1]
}

func (m *Messages) label(c string) string {
	if l, ok := m.Categories[strings.ToLower(c)]; ok {
		return l
	}
	if l, ok := m.Data[strings.ToLower(c)]; ok {
		return l
	}
	return c
}

func dedupe(cats []string, f func(string) string) []string {
	seen := map[string]bool{}
	var out []string
	for _, c := range cats {
		l := f(c)
		if !seen[l] {
			seen[l] = true
			out = append(out, l)
		}
	}
	return out
}

// labelList: safety categories, comma-separated ("Gewalt, illegale Handlungen").
func (m *Messages) labelList(cats []string) string {
	return strings.Join(dedupe(cats, m.label), ", ")
}

// dataList: privacy categories with article ("einen Namen und eine Adresse").
func (m *Messages) dataList(cats []string) string {
	return m.join(dedupe(cats, func(c string) string {
		if p, ok := m.Data[strings.ToLower(c)]; ok {
			return p
		}
		return m.label(c)
	}))
}

// finding: what the checks found, as a sentence start, e.g. "Deine Anfrage enthält einen Namen und berührt ein
// heikles Thema (Urheberrecht)".
func (m *Messages) finding(v Verdict) string {
	if len(v.Categories) == 1 && v.Categories[0] == "check-failed" {
		return m.FindingCheckFailed
	}
	if len(v.Categories) == 1 && v.Categories[0] == "unreadable" {
		return m.FindingUnreadable
	}
	var parts []string
	if len(v.Categories) > 0 {
		parts = append(parts, fill(m.FindingContains, "{data}", m.dataList(v.Categories)))
	}
	if len(v.Sensitive) > 0 {
		t := m.FindingSensitive
		if len(parts) > 0 {
			t = m.FindingAlsoSensitive
		}
		parts = append(parts, fill(t, "{categories}", m.labelList(v.Sensitive)))
	}
	return strings.Join(parts, " "+m.And+" ")
}

// noticeText: first line of a locally answered reply (mode enforce – also in the test mode, so the test looks like
// live operation).
func (m *Messages) noticeText(v Verdict) string {
	t := m.LocalNotice
	if checkFailed(v) {
		t = m.LocalNoticeCheckFailed
	}
	return fill(t, "{finding}", m.finding(v)) + "\n\n"
}

// localAgentText: a notice for an agent that answers with a local model anyway (guard.actLocal).
func (m *Messages) localAgentText(text string, v Verdict) string {
	return fill(text, "{finding}", m.finding(v)) + "\n\n"
}

// informText: first line of the agent model's answer in mode inform – what was found, answered as usual.
func (m *Messages) informText(v Verdict) string {
	t := m.InformPrivacy
	switch {
	case checkFailed(v):
		t = m.InformCheckFailed
	case len(v.Categories) == 0:
		t = m.InformSafety
	}
	return fill(t, "{finding}", m.finding(v)) + "\n\n"
}

// refusalText: the answer instead of the model's (chat) or the error message (image generation, speech).
func (m *Messages) refusalText(endpoint string, v Verdict) string {
	if v.SelfHarm {
		return m.SelfHarm
	}
	t := m.refusal(endpoint, v)
	if endpoint != EndpointChat && endpoint != EndpointResponses {
		t = strings.ReplaceAll(t, "**", "") // shown as an error message – no Markdown there
	}
	return t
}

func (m *Messages) refusal(endpoint string, v Verdict) string {
	if severe(v) {
		return fill(m.RefusedSevere, "{categories}", m.labelList(v.Categories))
	}
	if v.Unreadable && (len(v.Categories) == 0 || v.Categories[0] == "unreadable") {
		return m.NotSentUnreadable
	}
	what := m.WhatImages
	if endpoint == EndpointSpeech {
		what = m.WhatSpeech
	}
	if len(v.Categories) == 1 && v.Categories[0] == "check-failed" {
		return fill(m.NotSentCheckFailed, "{what}", what)
	}
	if endpoint == EndpointImage || endpoint == EndpointSpeech {
		return fill(m.NotSentExternalOnly, "{data}", m.dataList(v.Categories), "{what}", what)
	}
	return fill(m.NotSentNoLocal, "{data}", m.dataList(v.Categories))
}
