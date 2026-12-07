# Deploying Orbit to `orbitnet.in` (GoDaddy DNS + HTTPS Host)

## 1. Deploy Orbit (Render Free / Railway / Fly.io)
1. Push this repo (`main`) and connect it in **Render** (`New +` -> `Blueprint` -> selects `render.yaml`) or **Railway**.
2. Set the required environment variables:
   - `JARVIS_ENABLE_MULTI_USER=1`
   - `JARVIS_ENABLE_ONBOARDING=1`
   - `ORBIT_ALLOWED_EMAILS=you@gmail.com,friend@gmail.com` (invite-only beta allowlist)
   - `GEMINI_API_KEY=<your Google AI Studio key>`

## 2. Point `orbitnet.in` in GoDaddy DNS
1. Copy the host's custom domain target (e.g., `orbit-career-control.onrender.com`).
2. In **GoDaddy -> My Products -> `orbitnet.in` -> DNS**:
   - Add a `CNAME` record: `Name = app` (or `www`), `Value = orbit-career-control.onrender.com`
   - Or follow Render's apex `A` record IP for `orbitnet.in`.
3. Render/Railway automatically provisions a free **HTTPS (Let's Encrypt)** certificate so browser **STT (`🎤 Speak Answer`)** and **`Secure` session cookies** work.

## 3. Share with Your Friend
1. Your friend visits `https://app.orbitnet.in` (or `https://orbitnet.in`).
2. Only emails listed in `ORBIT_ALLOWED_EMAILS` can request a magic-link login; everyone else receives `403 Beta access is invite-only`.
