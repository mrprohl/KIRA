#!/usr/bin/env python3
"""Runs /opt/kira/setup.sh in a pseudo terminal with given answers (test run) – python3 run_setup.py <profile>.

Each answer is matched by a part of the question; a list gives the answers to repeated questions in order (wrong
input first, to test the checks). An unexpected question aborts with exit code 3, a question asked more than six
times with 4. All values are invented (example.com, 192.168.50.x, 203.0.113.x = documentation addresses, test keys).
Called by run-profiles.sh, which prepares /opt first.
"""
import sys
import pexpect

profile = sys.argv[1] if len(sys.argv) > 1 else "voll"

answers_voll = [
    ("Domain for KIRA", "kira.example.de"),
    ("Messages to Slack", "yes"),
    ("Strictness of the privacy check", ["11", "7"]),
    ("Strictness of the safety check", ["0", ""]),
    ("Fallback from Azure OpenAI", "no"),
    ("Fallback model for", ["kaputt", "anthropic/claude-sonnet-5-5", ""]),
    ("Hide expert elements of the interface", "yes"),
    ("Language of KIRA", ["fr", ""]),
    ("E-mail address for Let's Encrypt", "it@example.de"),
    ("upstream reverse proxy", "192.168.50.10"),
    ("Does the upstream proxy get the certificates", "no"),
    ("Internal IP of the Keycloak server", "192.168.50.99"),
    ("Set up Onyx (intranet search", "yes"),
    ("Domain for the Onyx web interface", "onyx.example.de"),
    ("Allowed IPs for the Onyx web interface", "203.0.113.10 192.168.50.0/24"),
    ("Document search per agent", "yes"),
    ("NAS address (name or IP", ["nas_bad!", "192.168.50.20"]),
    ("Share name (e.g. kira-docs)", "kira-docs"),
    ("Windows domain of the account", "HWK"),
    ("Account with read access to the share", "svc-kira"),
    ("More sub-folders to skip", "alt,entwurf"),
    ("Read scans, photos and handwriting", "yes"),
    ("Image model: cloud", ["cloud2", ""]),
    ("vk-docs) in USD per day", "3"),
    ("vk-docs) in USD per month", "30,5"),
    ("Log downloads of original files", "yes"),
    ("Keep the download log for", ["90", "120d"]),
    ("Password of the NAS account", "nas-pass-123"),
    ("key with admin rights for the document sync", "on_admin_1"),
    ("Onyx: key for the document search", ""),
    ("client secret of the client kira-docs", "docs-secret-1"),
    ("Admin interface on an own domain", "yes"),
    ("Domain for the admin interface", ["admin", "admin.example.de"]),
    ("Allowed IPs for the admin interface", "192.168.50.0/24 203.0.113.10"),
    ("Keycloak group of the admins of the admin interface", ["kira admins", "kira-admins", "kirahub-admins"]),
    ("client secret of the client kira-admin", "admin-secret-1"),
    ("Product page on an own domain", "yes"),
    ("Domain for the product page", ["www", "example.de"]),
    ("Product page: link to the imprint", ["http://example.de/impressum", "https://example.de/impressum"]),
    ("Product page: link to the privacy policy", ""),
    ("Enable image generation", "yes"),
    ("Image model in Bifrost", "openai/gpt-image-2"),
    ("Enable speech input and speech output", "yes"),
    ("OpenAI model for speech input", "gpt-transcribe"),
    ("OpenAI model for speech output", "gpt-tts"),
    ("Default voice for all users", "@@VOICE"),
    ("Code interpreter: KIRA runs Python", "yes"),
    ("How many code runs at the same time", ["40", "3"]),
    ("Privacy guard: check every request", "yes"),
    ("Test mode without own GPU servers", "no"),
    ("vLLM address of the privacy checker", ["192.168.50.50", "http://192.168.50.50:8101"]),
    ("vLLM address of the safety checker", "http://192.168.50.51:8102/"),
    ("vLLM address of the local answer model", "http://192.168.50.53:8104"),
    ("vLLM address of the embedding model", "http://192.168.50.52:8103"),
    ("Mode: observe, inform or enforce", ["strict", "inform"]),
    ("Privacy guard: weekly counts", "yes"),
    ("vLLM API key", ""),
    ("Restrict agents per Keycloak group", "yes"),
    ("How long does a login stay active", ""),
    ("How many messages may a user send per minute", ["viele", "5000", "30"]),
    ("Require users to accept the terms of use", "yes"),
    ("Link to the privacy policy", ["intranet/datenschutz", "https://intranet.example.de/datenschutz-kira"]),
    ("Link to the help page", "https://intranet.example.de/kira-hilfe?x=1&y=2"),
    ("Delete chats automatically after", ["5h", "400d", "90d"]),
    ("Delete temporary chats after", ["0h", "24H"]),
    ("Show the \"context window\" panel", "yes"),
    ("Summarise long chats automatically", ["15000", "150000"]),
    ("Keep Bifrost logs (requests, costs)", ["90", "36h", "30d"]),
    ("Largest allowed file in MB", ["60", ""]),
    ("Maximum number of files per message", "05"),
    ("Allow office file types only", "yes"),
    ("Should user data (e-mail, name)", "yes"),
    ("Should chat content", "no"),
    ("Set up the LAN block", "yes"),
    ("Domain for the LLM API", "llm.example.de"),
    ("Allowed IPs for the LLM API", "203.0.113.10 203.0.113.20"),
    ("Domain for the Bifrost web interface", ["", "bifrost.example.de"]),
    ("Allowed IPs for the Bifrost web interface", "192.168.50.0/24"),
    ("Anthropic API key", "sk-ant-api03-TESTTESTTEST"),
    ("OpenAI API key", "sk-proj-TESTTEST"),
    ("Name of the external service", "@@EXT"),
    ("Existing virtual key for crm", "@@VK"),
    ("Existing virtual key for auto-tool", ""),
    ("budget per 5 hours", "5"),
    ("LibreChat: budget per week", "10"),
    ("LibreChat: budget per month", "50,5"),
    ("Onyx: budget per day", "2"),
    ("Onyx: budget per month", "10"),
    ("crm: budget per day", "2"),
    ("crm: budget per month", "10"),
    ("auto-tool: budget per day", "1"),
    ("auto-tool: budget per month", "5"),
    ("Onyx: key for KIRA", ""),
    ("Monitoring with Uptime Kuma", "yes"),
    ("Slack incoming webhook URL", ["http://x", "https://hooks.slack.com/services/T0/B0/xyz"]),
    ("push URL for the container health", "https://monitoring.example.de/api/push/abc123?status=up"),
    ("push URL for the backup", "https://monitoring.example.de/api/push/def456"),
    ("Internal IP through which Uptime Kuma", "192.168.50.10"),
    ("the stacks now", "no"),
]
# like voll, but the privacy guard in test mode (cloud models via Bifrost, one of them on Azure)
answers_guardtest = None  # built below from answers_voll

answers_klein = [
    ("Messages to Slack", "no"),
    ("Language of KIRA", ""),
    ("Hide expert elements of the interface", "no"),
    ("Fallback from Azure OpenAI", "no"),
    ("Fallback model for", ""),
    ("Domain for KIRA", "kira.example.de"),
    ("E-mail address for Let's Encrypt", "it@example.de"),
    ("upstream reverse proxy", ""),
    ("Internal IP of the Keycloak server", ""),
    ("Set up Onyx (intranet search", "no"),
    ("Admin interface on an own domain", "no"),
    ("Product page on an own domain", "no"),
    ("Enable image generation", "no"),
    ("Enable speech input and speech output", "no"),
    ("Code interpreter: KIRA runs Python", "no"),
    ("Privacy guard: check every request", "no"),
    ("Restrict agents per Keycloak group", "no"),
    ("How long does a login stay active", "8h"),
    ("How many messages may a user send per minute", "0"),
    ("Require users to accept the terms of use", "no"),
    ("Link to the privacy policy", ""),
    ("Link to the help page", ""),
    ("Delete chats automatically after", ""),
    ("Delete temporary chats after", ""),
    ("Show the \"context window\" panel", "no"),
    ("Summarise long chats automatically", "0"),
    ("Keep Bifrost logs (requests, costs)", ""),
    ("Largest allowed file in MB", ""),
    ("Maximum number of files per message", ""),
    ("Allow office file types only", "no"),
    ("Should user data (e-mail, name)", "no"),
    ("Should chat content", "no"),
    ("Set up the LAN block", "no"),
    ("Domain for the LLM API", ""),
    ("Domain for the Bifrost web interface", "bifrost.example.de"),
    ("Allowed IPs for the Bifrost web interface", "203.0.113.10"),
    ("Anthropic API key", "sk-ant-api03-TESTTESTTEST"),
    ("OpenAI API key", "sk-proj-TESTTEST"),
    ("Name of the external service", ""),
    ("budget per 5 hours", "5"),
    ("LibreChat: budget per week", "10"),
    ("LibreChat: budget per month", "50"),
    ("Onyx: budget per day", "2"),
    ("Onyx: budget per month", "10"),
    ("Monitoring with Uptime Kuma", "no"),
    ("Slack incoming webhook URL", ""),
    ("the stacks now", "no"),
]
# second run: everything there, only the Onyx key and the start are asked
answers_wieder = [
    ("Onyx: key for KIRA", "on_testkey_123"),
    ("the stacks now", "no"),
]
# update of an existing installation: only the new questions
answers_update = [
    ("Admin interface on an own domain", "no"),
    ("Product page on an own domain", "no"),
    ("Code interpreter: KIRA runs Python", "no"),
    ("Privacy guard: check every request", "no"),
    ("Restrict agents per Keycloak group", "yes"),
    ("How many messages may a user send per minute", ""),
    ("Require users to accept the terms of use", "no"),
    ("Link to the privacy policy", ""),
    ("Link to the help page", ""),
    ("Delete chats automatically after", "365d"),
    ("Delete temporary chats after", "1h"),
    ("Show the \"context window\" panel", "no"),
    ("Summarise long chats automatically", ""),
    ("Keep Bifrost logs (requests, costs)", ""),
    ("Largest allowed file in MB", "50"),
    ("Maximum number of files per message", "50"),
    ("Allow office file types only", "no"),
    ("Onyx: key for KIRA", ""),
    ("the stacks now", "no"),
]
answers_builder = [
    ("Onyx: key for KIRA", ""),
    ("Keycloak: client ID of this client", ""),
    ("Keycloak: client secret of this client", ["s3cr$et", "s3cret-123"]),
    ("the stacks now", "no"),
]
for _lst in (answers_voll, answers_klein, answers_update, answers_wieder):
    _lst.insert(len(_lst) - 1, ("Keycloak: client ID of this client", ""))
    _lst.insert(len(_lst) - 1, ("Keycloak: client secret of this client", "s3cret-123"))
import copy
answers_guardtest = [x for x in copy.deepcopy(answers_voll) if not x[0].startswith(("vLLM address", "vLLM API key", "Test mode without"))]
_i = [x[0] for x in answers_guardtest].index("Privacy guard: check every request")
answers_guardtest[_i + 1:_i + 1] = [
    ("Test mode without own GPU servers", "yes"),
    ("Model for the privacy check", ""),
    ("Model for the safety check", ["claude", "azure/guard-mini"]),
    ("Azure OpenAI endpoint", ["http://kein-https", "https://kira-test.openai.azure.com"]),
    ("vk-guard) in USD per day", "3"),
    ("vk-guard) in USD per month", "30"),
    ("Azure OpenAI API key", "az-test-key-1"),
]
answers_guardtest.append(("Azure OpenAI deployment names", "guard-mini,text-embedding-3-small"))
answers_guardtest.append(("Test mode: own provider API key only for the privacy", "no"))
# guard test with own provider keys for the checks (Anthropic + Azure)
answers_guardkey = [x if x[0] != "Test mode: own provider API key only for the privacy" else (x[0], "yes") for x in copy.deepcopy(answers_guardtest)]
answers_guardkey += [("Checks with own key – Anthropic API key", "sk-ant-guard-TEST"),
                     ("Checks with own key – Azure OpenAI endpoint", ["kaputt", ""]),
                     ("Checks with own key – Azure OpenAI API key", "az-guard-key")]
# guard test without a main Anthropic key, but an own Anthropic key for the checks
answers_guardnoclaude = [x for x in copy.deepcopy(answers_guardkey) if not x[0].startswith(("Anthropic API key", "Checks with own key"))]
answers_guardnoclaude = [x if x[0] != "Model for the safety check" else (x[0], "") for x in answers_guardnoclaude]
answers_guardnoclaude = [x for x in answers_guardnoclaude if not x[0].startswith(("Azure OpenAI endpoint", "Azure OpenAI deployment", "Azure OpenAI API key"))]
answers_guardnoclaude[0:0] = [
    ("Anthropic API key (sk-ant", ""),
    ("Azure OpenAI endpoint", ""),
    ("Checks with own key – Anthropic API key", "sk-ant-guard-TEST"),
    ("Replacement model for anthropic/claude-sonnet-5-5", "openai/gpt-6.1-sol"),
    ("Replacement model for anthropic/claude-opus-5-5", "openai/gpt-6-astra"),
    ("Replacement model for anthropic/claude-haiku-5-5", "openai/gpt-6-luna"),
]
for _lst in (answers_voll, answers_klein, answers_update, answers_wieder):
    _lst.insert(0, ("Azure OpenAI endpoint", ""))
# like voll, but without OpenAI: Azure OpenAI instead, replacement models via Bifrost routing
answers_noopenai = [x for x in copy.deepcopy(answers_voll) if not x[0].startswith(("OpenAI API key", "Azure OpenAI endpoint"))]
answers_noopenai[0:0] = [
    ("OpenAI API key", ""),
    ("Azure OpenAI endpoint", "https://kira-az.openai.azure.com"),
    ("Azure OpenAI deployment names", ["gpt mini", "gpt-mini,emb-small"]),
    ("Azure OpenAI API key", "az-key-2"),
    ("Replacement model for openai/gpt-6.1-terra", ["openai/gpt-6.1-terra", "azure/gibtsnicht", "azure/gpt-mini"]),
    ("Replacement model for openai/gpt-6-luna", "anthropic/claude-haiku-5-5"),
    ("Replacement model for openai/gpt-6.1-sol", "anthropic/claude-sonnet-5-5"),
    ("Replacement model for openai/gpt-6-astra", "anthropic/claude-opus-5-5"),
    ("Replacement model for openai/gpt-image-2", ""),
    ("Replacement model for openai/gpt-transcribe", ""),
    ("Replacement model for openai/gpt-tts", ""),
]
answers_noclaude = [x for x in copy.deepcopy(answers_voll) if not x[0].startswith("Anthropic API key")]
answers_noclaude[0:0] = [
    ("Anthropic API key", ""),
    ("Replacement model for anthropic/claude-sonnet-5-5", "openai/gpt-6.1-sol"),
    ("Replacement model for anthropic/claude-opus-5-5", "openai/gpt-6-astra"),
    ("Replacement model for anthropic/claude-haiku-5-5", "openai/gpt-6-luna"),
]
answers_proxycerts = [x if x[0] != "Does the upstream proxy get the certificates" else (x[0], "yes") for x in copy.deepcopy(answers_voll)]
answers_azimage = [x for x in copy.deepcopy(answers_voll) if x[0] not in ("Image model in Bifrost", "Azure OpenAI endpoint")]
answers_azimage[0:0] = [("Image model in Bifrost", ["azure gpt", "azure/gpt-image-2"]),
                        ("Azure OpenAI endpoint", "https://kira-img.openai.azure.com"),
                        ("Azure OpenAI deployment names", "gpt-mini"),
                        ("Azure OpenAI API key", "az-img-key")]
answers_guardvision = [x if x[0] != "Image model: cloud" else (x[0], "local") for x in copy.deepcopy(answers_guardtest)]
answers_guardvision += [("vLLM address of the local image model", ["192.168.50.54", "http://192.168.50.54:8105"]), ("vLLM API key", "")]
answers_english = [x if x[0] != "Language of KIRA" else (x[0], "en") for x in copy.deepcopy(answers_guardtest)]
answers_guardnoslack = [x if x[0] != "Messages to Slack" else (x[0], "no") for x in copy.deepcopy(answers_guardtest)]
answers = {"guardnoslack": answers_guardnoslack, "english": answers_english, "guardvision": answers_guardvision, "azimage": answers_azimage, "proxycerts": answers_proxycerts, "builder": answers_builder, "guardtest": answers_guardtest, "guardkey": answers_guardkey, "guardnoclaude": answers_guardnoclaude, "noopenai": answers_noopenai, "noclaude": answers_noclaude, "update": answers_update, "voll": answers_voll, "klein": answers_klein, "wieder": answers_wieder}[profile]
import re
patterns = [re.escape(p) + r"[^\n]*: " for p, _ in answers]

child = pexpect.spawn("bash /opt/kira/setup.sh", encoding="utf-8", timeout=60)
child.logfile_read = sys.stdout
asked = []
voice_seq = ["Roboter", ""]
vk_seq = ["kaputt", "sk-bf-test-crm-key"]
ext_seq = ["Crm", "invalid!", "onyx", "crm", "auto tool"]
while True:
    i = child.expect(patterns + [pexpect.EOF, pexpect.TIMEOUT])
    if i < len(patterns):
        asked.append(patterns[i])
        if asked.count(patterns[i]) > 6:
            print("\n### ENDLESS LOOP – aborted ###", patterns[i]); child.terminate(force=True); sys.exit(4)
        ans = answers[i][1]
        if isinstance(ans, list):
            ans = ans.pop(0) if len(ans) > 1 else ans[0]
        if ans == "@@EXT":
            ans = ext_seq.pop(0) if ext_seq else ""
        if ans == "@@VOICE":
            ans = voice_seq.pop(0)
        if ans == "@@VK":
            ans = vk_seq.pop(0)
        child.sendline(ans)
        sys.stderr.write(f'DBG {answers[i][0]!r} -> {ans!r}\n')
    elif i == len(patterns):
        break
    else:
        print("\n### UNEXPECTED QUESTION – aborted ###", i, repr(child.before[-200:]), repr(child.after))
        child.sendline("")
        child.terminate(force=True)
        sys.exit(3)
child.close()
print(f"\n### exit code: {child.exitstatus}, answered: {len(asked)} ###")
sys.exit(child.exitstatus or 0)
