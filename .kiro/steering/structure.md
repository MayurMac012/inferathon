# Repository Layout
- `app/api/` - FastAPI routes (`/webhook/whatsapp`, `/simulator/send`, `/health`)
- `app/agent/` - Agent orchestrator, tool definitions, and reasoning trace logger
- `app/services/sie_client.py` - Thin client for SIE encode, score, extract, and generate
- `app/services/whatsapp.py` - Adapter pattern (`MockWhatsAppAdapter` + `MetaWhatsAppAdapter`)
- `app/data/` - Sample Indian SMB catalog, policies, and seed SQLite DB
- `web/` - WhatsApp chat simulator + live agent decision/SIE trace panel
- `tests/` - Pytest unit and integration tests