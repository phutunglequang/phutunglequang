# Publish through GitHub Pages and Cloudflare

The Streamlit app needs a Python process and persistent local storage. GitHub Pages
hosts only the static landing page; it does not run `app.py`. Keep Streamlit on the
always-on PC and publish it through a named Cloudflare Tunnel.

## 1. Start Streamlit on the PC

In PowerShell, from the project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\scripts\start_streamlit.ps1
```

The script binds Streamlit to `127.0.0.1:8501`, not to a public network interface.
Keep this process running. The app's SQLite database remains on this PC.

## 2. Create and run a named Cloudflare Tunnel

Install `cloudflared` on the PC, then authenticate and create a named tunnel:

```powershell
cloudflared tunnel login
cloudflared tunnel create phutunglequang
cloudflared tunnel route dns phutunglequang app.example.com
```

Replace `app.example.com` with a hostname in a domain managed by Cloudflare.
Create `%USERPROFILE%\.cloudflared\config.yml` using the tunnel UUID and credentials
file created by `cloudflared`:

```yaml
tunnel: <TUNNEL-UUID>
credentials-file: C:\Users\<WINDOWS-USER>\.cloudflared\<TUNNEL-UUID>.json

ingress:
  - hostname: app.example.com
    service: http://127.0.0.1:8501
  - service: http_status:404
```

Keep the credentials file outside the repository. In a separate PowerShell window,
run:

```powershell
cloudflared tunnel run phutunglequang
```

Do not use a Quick Tunnel as the published address: its hostname is temporary and
the public URL can change.

## 3. Require Cloudflare Access before opening the app

Before sharing the hostname:

1. In Cloudflare Zero Trust, create an Access self-hosted application for
   `app.example.com`.
2. Add an allow policy limited to the intended user email addresses or identity
   provider. Leave other visitors denied.
3. Verify in a private browser window that an unauthenticated visitor sees the
   Access login and cannot load Streamlit directly.

The GitHub Pages button is only a link. Cloudflare Access is what authenticates
visitors; the landing page does not accept or store passwords.

## 4. Publish the landing page with GitHub Pages

1. Set the GitHub Pages source to the `main` branch and `/docs` directory.
2. Edit `docs/app-config.js` and set `window.APP_URL` to the HTTPS hostname protected
   by Cloudflare Access, for example:

   ```javascript
   window.APP_URL = "https://app.example.com";
   ```

3. Push the changes and open the GitHub Pages URL. Select **Đăng nhập**; Cloudflare
   Access should authenticate the visitor before the Streamlit app loads.

Do not put passwords, Cloudflare tokens, tunnel credentials, or `.streamlit/secrets.toml`
in GitHub Pages or this repository. Back up the PC's SQLite database and product image
directory separately.
