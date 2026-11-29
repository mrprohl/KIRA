#!/usr/bin/env python3
# ============================================================================
# model-fallbacks.py – fallback chains for the chat models in use, called by setup.sh (Python standard library only).
#
#   MODELS              chat models in use (agents, model groups, titles, document sync), space-separated
#   IMAGE_MODELS        image models in use – only the same model at the other OpenAI provider, never asked
#   HAVE_PROVIDERS      providers with a key: anthropic openai azure
#   AZURE_DEPLOYMENTS   Azure OpenAI deployment names, comma-separated
#   MODEL_REPLACEMENTS  "provider/model=provider/model …" for providers that are not set up (rp-… rules)
#   MODEL_FALLBACKS     own fallbacks "provider/model=provider/model[,provider/model] …"; "=none" = no fallback
#   DEFAULT_FALLBACKS   defaults "model=fallback …" and OPENAI_MODELS the OpenAI models – both from kira/models.env
#   AZURE_FALLBACK_OUT  "false" = Azure OpenAI models fall back only to other Azure deployments (data stays in the
#                       Azure region), never asked for another provider
#
#   model-fallbacks.py missing   models that have no fallback yet and are not decided in MODEL_FALLBACKS (one per line)
#   model-fallbacks.py chains    JSON {"<effective model>": ["<fallback>", …]} – effective = after replacement
#
# Chain of one model, in this order: the same model at the other OpenAI provider (openai/<m> ↔ azure/<m>, if Azure
# has a deployment of that name), then the own fallback from MODEL_FALLBACKS, otherwise the default of the provider
# family (Claude ↔ GPT). Targets of a provider that is not set up are replaced or dropped.
# ============================================================================
import json
import os
import sys


def pairs(text):
    out = {}
    for item in (text or "").split():
        if "=" in item:
            src, dst = item.split("=", 1)
            out[src.strip()] = dst.strip()
    return out


# defaults of the provider families and the known OpenAI models: kira/models.env (passed on by setup.sh)
DEFAULTS = {src: [dst] for src, dst in pairs(os.environ.get("DEFAULT_FALLBACKS")).items()}
OPENAI_MODELS = set(os.environ.get("OPENAI_MODELS", "").split()) | {m.split("/", 1)[1] for m in DEFAULTS
                                                                     if m.startswith("openai/")}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "chains"
    have = set(os.environ.get("HAVE_PROVIDERS", "").split())
    deps = {d for d in os.environ.get("AZURE_DEPLOYMENTS", "").split(",") if d} if "azure" in have else set()
    repl = pairs(os.environ.get("MODEL_REPLACEMENTS"))
    own = pairs(os.environ.get("MODEL_FALLBACKS"))
    azure_out = os.environ.get("AZURE_FALLBACK_OUT", "true") != "false"
    models = [m for m in dict.fromkeys(os.environ.get("MODELS", "").split()) if "/" in m]
    images = [m for m in dict.fromkeys(os.environ.get("IMAGE_MODELS", "").split()) if "/" in m]
    if "azure" in have:                # the image deployment comes from IMAGE_MODEL, not from AZURE_DEPLOYMENTS
        deps |= {m.split("/", 1)[1] for m in images if m.startswith("azure/")}
    openai_known = OPENAI_MODELS | {m.split("/", 1)[1] for m in models + images if m.split("/", 1)[0] in ("openai", "azure")
                                    and (m.startswith("openai/") or m in images)}

    def available(m):
        prov, name = m.split("/", 1)
        if prov == "azure":
            return name in deps
        return prov in have

    def effective(m):
        return m if available(m) else repl.get(m, "")

    def chain(m, same_only=False):
        prov, name = m.split("/", 1)
        out = []
        if prov == "openai" and name in deps:
            out.append(f"azure/{name}")                      # same model at Azure OpenAI
        if prov == "azure" and "openai" in have and name in openai_known:
            out.append(f"openai/{name}")                     # same model at OpenAI
        if same_only or own.get(m) == "none":
            pass
        elif m in own:
            out += [t.strip() for t in own[m].split(",") if t.strip()]
        else:
            out += DEFAULTS.get(m) or (DEFAULTS.get(f"openai/{name}", []) if prov == "azure" else [])
        result = []
        for t in out:
            t = effective(t)
            if prov == "azure" and not azure_out and not t.startswith("azure/"):
                continue                                  # stays in the Azure region
            if t and t != m and t not in result:
                result.append(t)
        return result

    chains = {}
    for m in models:
        e = effective(m)
        if e:
            chains[e] = chain(e)
    for m in images:
        e = effective(m)
        if e:
            chains[e] = chain(e, same_only=True)
    if mode == "missing":
        for e, c in chains.items():
            if not c and e not in own and e not in images and (azure_out or not e.startswith("azure/")):
                print(e)
    else:
        print(json.dumps(chains, sort_keys=True))


if __name__ == "__main__":
    main()
