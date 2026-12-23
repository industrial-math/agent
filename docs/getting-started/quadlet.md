# Run it with Podman quadlets

On a server with rootless Podman and systemd (Fedora CoreOS, uCore, ...), IMGAgent runs as a quadlet instead of the Compose stack of [Run the container](deploy.md). A Cloudflare Tunnel makes it reachable for GitHub, so the server needs no open ports and no reverse proxy.

```mermaid
graph LR
  G[GitHub webhook] -->|HTTPS| C[Cloudflare]
  C -->|tunnel| D[cloudflared]
  D -->|"http://imgagent:8080, network web"| I[imgagent]
  I -->|HTTPS| A[GitHub and Claude APIs]
```

The files are in `quadlet/`:

| File | Unit | What it is |
|---|---|---|
| `imgagent.container` | `imgagent.service` | IMGAgent, from the image `ghcr.io/industrial-math/agent:latest` that the *Build image* workflow pushes from `main` |
| `web.network` | `web-network.service` | the network `web`, shared by the tunnel and everything it publishes |
| `cloudflared.container` | `cloudflared.service` | the Cloudflare Tunnel |

One `web` network and one tunnel serve all sites on a server. If yours already has them, link only `imgagent.container` and skip the tunnel steps below. The container keeps no state: there are no volumes to back up or to move.

You need the App ID, the webhook secret and the private key from [Register and install the GitHub App](github-app.md), a Claude Console API key, and a domain whose DNS is managed by Cloudflare.

## 1. Settings and private key

Run everything as the user that runs the containers, without `sudo`:

```bash
git clone https://github.com/industrial-math/agent.git ~/agent
mkdir -p ~/.config/imgagent ~/.config/containers/systemd
install -m 600 ~/agent/.env.example ~/.config/imgagent/imgagent.env    # then fill it in
podman secret create imgagent_private_key imgagent.pem                 # the App's private key file
```

The [required settings](deploy.md#required-settings) are the same as for Compose. An existing `.env` works as it is, unless it has quotes around values: Podman keeps them as part of the value, so remove them. `IMGAGENT_PORT` has no effect here, because no port is published.

Once the secret exists, the `.pem` file isn't needed on the server any more.

## 2. The tunnel

1. In the [Cloudflare dashboard](https://dash.cloudflare.com), open *Networking → Tunnels → Create a tunnel* and give it a name.
2. The next page shows an install command. Don't run it: copy only the token in it, the long string that starts with `eyJ`.
3. Store the token as a Podman secret. This asks for it without leaving it in the shell history:

    ```bash
    read -rs TOKEN && printf %s "$TOKEN" | podman secret create cf_tunnel_token - ; unset TOKEN
    ```

The tunnel only connects out, to Cloudflare on port 7844 (UDP, or TCP as a fallback). A restrictive firewall must allow that.

## 3. Start

```bash
ln -s ~/agent/quadlet/{imgagent.container,web.network,cloudflared.container} ~/.config/containers/systemd/
loginctl enable-linger "$USER"      # keep the containers running without a login, and start them at boot
systemctl --user daemon-reload
systemctl --user start imgagent cloudflared
journalctl --user -u imgagent -f    # expect "signed in as the GitHub App imgagent"
```

Quadlet units are enabled by their `[Install]` section, so `systemctl enable` isn't needed. The tunnel should now show as *Healthy* in the dashboard.

## 4. The hostname

In the dashboard, open the tunnel, then *Routes → Add route → Published application*:

| Field | Value |
|---|---|
| Subdomain and domain | e.g. `imgagent` and `example.org` |
| Path | leave empty |
| Service URL | `http://imgagent:8080` |

Cloudflare creates the DNS record and the certificate. Use a single-level subdomain: `imgagent.example.org` is covered by the free certificate, `imgagent.apps.example.org` isn't.

`https://imgagent.example.org/healthz` should now answer `ok`.

!!! warning
    Don't put a Cloudflare Access policy on this hostname, and leave *Bot Fight Mode* off for the domain: GitHub can't log in or solve a challenge, so its deliveries could fail. Bot Fight Mode [can't be skipped](https://developers.cloudflare.com/bots/troubleshooting/false-positives/) by a rule for one hostname. The server checks the signature of every delivery itself, see [Signatures](expose.md#signatures).

## 5. Point GitHub at it

In the App's settings, set the **Webhook URL** to `https://imgagent.example.org/webhook`. Then [test the connection](expose.md#test-the-connection).

### Moving from another server

The App, its installations, the webhook secret and the private key stay the same. Copy the old `.env` to `~/.config/imgagent/imgagent.env` and create the secret from the old `imgagent.pem`. GitHub sends each event to one Webhook URL only, so both servers can run while you switch:

1. Do steps 1 to 4 and check `/healthz`.
2. Change the Webhook URL and test it. To go back, change it back.
3. When the old server has finished its running jobs, stop it there with `docker compose down`, and delete its `.env` and `imgagent.pem`.

## Update

`imgagent.container` and `cloudflared.container` are marked for Podman's auto-update. Switch on its daily timer once, and new images are pulled and the containers restarted:

```bash
systemctl --user enable --now podman-auto-update.timer
```

To update right away, run `podman auto-update`. A restart drops jobs that are running, so write the command again if one was. After a change of the files in `quadlet/`, run `git -C ~/agent pull`, `systemctl --user daemon-reload` and `systemctl --user restart imgagent`.

After changing `imgagent.env`, restart `imgagent`. To replace a secret, use `podman secret create --replace` and restart the container that uses it.

## What the quadlet sets up

`imgagent.container` has the restrictions of `compose.yaml` (read-only root file system, no new privileges, the private key as a secret) and also drops all capabilities. The differences:

| Setting | Effect |
|---|---|
| no `PublishPort` | only containers on the network `web` reach the server |
| `Tmpfs=/tmp:size=1g` | the clones, in memory; 2 GB in `compose.yaml` |
| `--memory=1536m` | the limit for the container, including `/tmp`. For large repositories or more `IMGAGENT_WORKERS`, raise both |
| `Secret=...,uid=10001,mode=0400` | only the container's user can read the key |

!!! note
    A read-only container with a secret needs the OCI runtime `crun`, the default on Fedora. With some versions of `runc` it fails with `create mountpoint for /run/secrets/...: read-only file system`. `podman info --format '{{.Host.OCIRuntime.Name}}'` shows which one is used.

Next: [Per-repository setup](per-repository.md).
