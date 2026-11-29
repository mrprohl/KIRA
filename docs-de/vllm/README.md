# vLLM-Server für den Privacy Guard und das lokale Bildmodell

Vorlagen für die GPU-Server des Privacy Guard (Kapitel „Privacy Guard“) und des lokalen Bildmodells des Dokumenten-Syncs
(Kapitel „Dokumente je Agent“, `DOCS_VISION_MODE=local` – auch ohne Privacy Guard). Sie laufen **auf den GPU-Servern,
nicht auf dem KIRA-Server** – eine vLLM-Instanz je Modell, jede mit eigener env-Datei.

| Instanz | Vorlage | Bereitgestellter Name | Port | Server |
|---|---|---|---|---|
| Datenschutzprüfung | `privacy.env.example` | `kira-privacy` | 8101 | privacy |
| Sicherheitsprüfung | `safety.env.example` | `kira-safety` | 8102 | safety |
| Embeddings | `embedding.env.example` | `kira-embedding` | 8103 | embedding (eigener Server, kleine GPU) |
| Lokales Antwortmodell | `answer.env.example` | `kira-answer` | 8104 | answer |
| Lokales Bildmodell (Dokumente, optional) | `vision.env.example` | `kira-vision` | 8105 | vision (oder neben einer anderen Instanz) |

Die **bereitgestellten Namen** sind fest – KIRA spricht die Modelle darüber an. Welches Modell hinter einem Namen steht,
entscheidet ihr (`MODEL=`). Die Ports sind nur Vorschläge; KIRA bekommt in `setup.sh` die vollständige Adresse jeder
Instanz.

## Einen Server einrichten

Voraussetzungen: NVIDIA-Treiber, NVIDIA Container Toolkit
(https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/), Docker mit Compose ≥ 2.20.

```bash
mkdir -p /opt/vllm && cp compose.yml privacy.env.example /opt/vllm/ && cd /opt/vllm
cp privacy.env.example privacy.env && chmod 600 privacy.env
nano privacy.env          # VLLM_TAG (Version festlegen), VLLM_API_KEY, BIND_IP
docker compose --env-file privacy.env up -d
docker logs -f kira-privacy          # der erste Start lädt das Modell herunter
curl -s -H "Authorization: Bearer <schlüssel>" http://127.0.0.1:8101/v1/models
```

Auf den anderen Servern genauso mit ihrer env-Datei. Das Embedding-Modell hat einen eigenen Server, damit die
Dokumenten-Uploads (viele Embeddings auf einmal) nie die Datenschutzprüfungen bremsen, auf die jede Anfrage wartet. Wer
trotzdem beides auf einer GPU will: die FP8-Variante der Datenschutzprüfung und `GPU_MEM` beider zusammen unter 0,95.

- **API-Schlüssel:** derselbe auf allen Instanzen und in `/opt/bifrost/env/bifrost.env` (`VLLM_API_KEY`) auf dem
  KIRA-Server. `setup.sh` erzeugt einen, wenn ihr das Feld leer lasst: `grep ^VLLM_API_KEY /opt/bifrost/env/bifrost.env`.
- **Firewall der GPU-Server:** den Port nur vom KIRA-Server erlauben (z. B.
  `ufw allow from <KIRA-IP> to any port 8101 proto tcp`). vLLM spricht unverschlüsseltes HTTP; in einem nicht
  vertrauenswürdigen LAN einen Reverse Proxy mit TLS davorsetzen und `https://…` in `setup.sh` verwenden.
- **Antwortmodell:** `Qwen3.8-Flash-Next` ist neu (Architektur `qwen4_exp`) – es braucht ein aktuelles vLLM. Mit FP8 und
  Tensor-Parallelität wie in der Vorlage beginnen (`GPU_DEVICES`/`TP_SIZE` passend zum Server); lädt es nicht (GPUs ohne
  natives FP8 führen es nur mit FP8-Gewichten aus), BF16 mit Expert-Parallelität versuchen oder `Qwen/Qwen3.8-27B` als
  Ausweichmodell nutzen. Vor der Nutzung die Lizenz lesen (Qwen Community License).
- **Werkzeugaufrufe:** Agenten nutzen Werkzeuge (Dokumentensuche, Intranet). Das Antwortmodell braucht
  `--enable-auto-tool-choice` und den Tool-Call-Parser aus seiner Model Card.
- **Embeddings:** `--runner pooling` (neueres vLLM) oder `--task embed` (älteres) – `vllm serve --help`.

## Prüfung vom KIRA-Server

```bash
bash /opt/kira/scripts/self-test.sh            # Abschnitt „Privacy Guard“: alle vier von Bifrost erreichbar
bash /opt/kira/scripts/self-test.sh --request  # zusätzlich eine Testanfrage mit einer Test-IBAN
```
