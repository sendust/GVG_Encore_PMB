# GVG Encore PMB virtual panel

Web-based virtual PMB control panels for a Grass Valley Encore router control system.
The backend signs on to the Encore controllers as native PMB panels (CPL over UDP) and lets users
Take sources to pre-assigned destinations from a browser.

![UI](encore_pmb.png)

- `backend/` - web backend (Python stdlib only), see [backend/README.md](backend/README.md)
- `PROTOCOL.md`, `notes/` - reverse-engineered CPL protocol and PMB behaviour
- `cpl.py`, `vpanel.py` - protocol library and CLI virtual panel
- `tools/` - pcap decoder and analysis helpers; `backend/tools/encoresim.py` - Encore simulator for testing
