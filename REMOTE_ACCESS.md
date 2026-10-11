# Remote access — research and decision (2026-09-13)

Goal: open the babycall page from anywhere (iPhone Safari PWA on cellular, desktop browsers)
with access limited to exactly two people. Status: **implemented 2026-10-11** — Pi on the tailnet as
`babycall.<tailnet>.ts.net` (<tailscale-ip>), trusted cert live, internal ports locked to localhost.
Remaining: phones (Tailscale app + re-add PWA from the ts.net address) and an on-cellular test.

## What in this repo decides the option

- **WebRTC media is UDP straight to the Pi.** go2rtc listens on `:8555` and advertises a single
  hardcoded LAN candidate `10.0.0.27:8555` (`stream/go2rtc.yaml:19-22`). Only signaling goes through
  nginx (`pi/nginx.conf:42-49`). Any HTTP-only tunnel (Cloudflare Tunnel, Tailscale Funnel) carries
  the signaling WebSocket but not the media, so the video never starts. go2rtc's docs say this outright:
  WebRTC media cannot be transferred inside an HTTP connection. The player *can* fall back to MSE over
  WebSocket (`web/video-rtc.js` default mode is `webrtc,mse,hls,mjpeg`), but `web/index.html:345,354`
  currently force `mode = 'webrtc'`.
- **Web Push needs a publicly trusted certificate.** Service-worker registration fails on the
  self-signed cert even after clicking through the warning (`web/index.html:573-582`). The cert from
  `pi/setup-https.sh` is self-signed for `babycall.local` + `10.0.0.27`, so push is currently dead even
  on the LAN. Apple additionally requires the PWA to be added to the Home Screen and permission requested
  from a tap (both already satisfied).
- **There is no authentication anywhere.** nginx has none. go2rtc's API `:1984`, WebRTC `:8555` and
  default RTSP `:8554`, and the SSE/push server `:8080` (`detection/server.py:289`) all bind
  `0.0.0.0`. `/go2rtc/` proxies the *entire* go2rtc API, which can define `exec:` streams, i.e. shell
  on the Pi. `POST /api/push-subscribe` is unauthenticated; subscriptions live in tmpfs and vanish on
  reboot (`detection/server.py:22`).
- **The frontend is hostname-agnostic.** go2rtc, SSE and API URLs are all relative
  (`web/index.html:347,356,405,550`), so the page works under any origin. One catch: `web/sw.js:22-35`
  focuses windows whose URL contains the substring `babycall`, so keep that in whatever hostname we end
  up with.

## Options

| | Cost | Effort | Open from cellular | WebRTC | Security |
|---|---|---|---|---|---|
| **Tailscale** (Serve / `tailscale cert`) | $0 — free Personal plan allows 6 users since April 2026 | ~1 h | VPN must be on. iOS "VPN On Demand = Always" automates it at a battery cost | **Unchanged.** UDP flows over WireGuard; falls back to DERP relays (TCP 443) if direct fails | Best. Nothing reachable from the internet |
| **Cloudflare Tunnel + Access** (email one-time PIN) | ~$10/yr for a domain | 2–3 h | Yes, plain HTTPS, no VPN | **Broken as-is.** Needs player switched to MSE over WebSocket (+0.5–2 s latency) or a TURN server (Cloudflare TURN $0.05/GB) | Very good. Pi never directly reachable, but Cloudflare terminates TLS and sees the stream |
| WireGuard + router port-forward + DDNS | $0, maybe an ISP fee for a public IP | ~3 h + ISP call | VPN on-demand; iOS SSID-exclusion rules are flaky | Works | Publishes home IP. Dead if the ISP uses CGNAT (Altibox commonly does; check router WAN IP vs whatismyip) |
| Public nginx + Authelia + Let's Encrypt | ~$10/yr | 4–6 h + ongoing patching | Yes | Works, but 8555 must be forwarded and mobile NAT often needs TURN anyway | Weakest. nginx/go2rtc on the open internet, we own the patch cadence |
| Tailscale Funnel | $0 | ~1 h | Yes | Broken (TCP only) | **No auth at all.** Rejected |

Cross-cutting facts:

- Web Push is delivered by Apple's push service. The Pi sends *outbound* to Apple, so alerts arrive on
  the phone regardless of whether the VPN is up. Only *opening the page* needs the tunnel.
- go2rtc's own `api.username/password` is bypassed for requests from localhost, so with nginx proxying
  from 127.0.0.1 all auth must live in front of nginx (or `local_auth: true`). Moot on a tailnet.
- ntfy or Pushover ($4.99 one-time per platform) are optional belt-and-braces alert channels that need
  no inbound connectivity. Self-hosted ntfy needs `upstream-base-url` for instant iOS delivery.

## Decision: Tailscale

Free for two people, about an hour of work, WebRTC pipeline untouched, and `tailscale cert` issues a
real Let's Encrypt certificate for `babycall.<tailnet>.ts.net`, which is what finally unlocks push.

Fallback if the VPN toggle turns out to be unacceptable in daily use: Cloudflare Tunnel + Access with
the player in `mse` mode. Test MSE playback of our exact codecs in iOS Safari standalone mode on the LAN
*before* committing to that path; Safari MSE has historically been the weak spot.

### Does this handle DDoS and attacks?

Yes, for the class of risk that matters here.

- With Tailscale **nothing on the Pi is reachable from the public internet.** The Pi only makes
  outbound connections to Tailscale's coordination server and DERP relays. There is no port to flood,
  scan, brute-force or exploit. The router keeps zero forwarded ports and the home IP is never
  published anywhere (unlike DDNS).
- What remains: (1) the two Tailscale accounts, so protect the identity-provider login (Google/Apple)
  with 2FA — that is the real front door; (2) the phones and Mac themselves; (3) Tailscale's own
  infrastructure — a DDoS against Tailscale takes the tunnel down for a while, it does not expose the Pi.
- Default tailnet ACL lets every device reach every other. Fine for two people; tighten if more devices
  join.
- Contrast: port-forwarding puts nginx/go2rtc on the open internet. Cloudflare also shields the Pi and
  absorbs DDoS at its edge, but sees the plaintext stream.
- Hygiene worth doing during implementation anyway: bind go2rtc API + RTSP and `server.py` to
  `127.0.0.1`, and persist push subscriptions off tmpfs. On a tailnet these are defence-in-depth.

## What was implemented (2026-10-11)

- Tailscale 1.104.1 on the Pi, `--hostname=babycall`, owner login is an Apple "Hide My Email" relay address.
- `pi/babycall-cert.service` + weekly `.timer` run `tailscale cert` into `/etc/ssl/babycall-ts/` and reload nginx.
- `pi/nginx.conf` has one server block per name (LAN self-signed, Tailscale trusted) sharing
  `pi/nginx-locations.conf`. Only `/go2rtc/api/ws` is proxied now; the rest of the go2rtc API returns 404.
- Bound to 127.0.0.1: go2rtc API `:1984`, go2rtc RTSP `:8554`, push/SSE server `:8080`. Only nginx (80/443)
  and WebRTC media (8555) listen on the network.
- `stream/go2rtc.yaml` advertises the Tailscale IP as a second WebRTC candidate.
- Push subscriptions moved from tmpfs to `/var/lib/babycall/` (systemd `StateDirectory`), so they survive reboots.
- Found while verifying: cry detection had been failing on every frame (model input shape, then a JSON
  serialization error), so no events or alerts were produced. Fixed in `detection/detect.py`.
  Then a third cause: live events lived in `/run/shm` (= `/dev/shm`), which systemd-logind's default
  `RemoveIPC=yes` wipes whenever the user's last SSH session ends. Moved to the services' own
  `/run/babycall` (RuntimeDirectory); the cry log moved to `/var/lib/babycall` so the timeline survives reboots.

## Original implementation sketch

1. `tailscale up` on the Pi, machine name `babycall`. In the admin console enable MagicDNS and HTTPS.
   Invite the second user (own login, own devices; free plan covers it).
2. Certificate: `tailscale cert babycall.<tailnet>.ts.net`, point `pi/nginx.conf:12-13` at the
   resulting files and add a renewal timer (90-day certs). Alternative: `tailscale serve --bg
   https+insecure://localhost:443` and let Tailscale terminate TLS. Either way nginx stays the single
   front door. Machine names land in the public Certificate Transparency log; acceptable.
3. Add the Pi's Tailscale IP (`100.x.y.z:8555`) to `webrtc.candidates` in `stream/go2rtc.yaml`.
4. Hygiene binds above. `deploy.sh` and `pi/setup-https.sh` (which exits early if a cert exists) need
   small adjustments.
5. iPhones: install Tailscale, set VPN On Demand to Always (or accept a manual toggle). Re-add the PWA
   from the `ts.net` origin; push subscriptions are per-origin.
6. Verify: WebRTC on cellular (`tailscale status` shows direct vs `relay`; two H.264 streams over DERP
   may stutter), push arrives with the VPN off, tapping the notification opens a page that loads.

## Sources

- Tailscale: https://tailscale.com/pricing · https://tailscale.com/docs/account/manage-plans/free-plans-discounts ·
  https://tailscale.com/kb/1153/enabling-https · https://tailscale.com/kb/1312/serve · https://tailscale.com/kb/1223/funnel ·
  https://tailscale.com/docs/reference/connection-types · https://tailscale.com/docs/features/client/ios-vpn-on-demand ·
  battery/stuck-VPN reports https://github.com/tailscale/tailscale/issues/7386 and /issues/17157
- Cloudflare: https://developers.cloudflare.com/cloudflare-one/policies/access/ ·
  https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/ ·
  https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/routing-to-tunnel/dns/ ·
  https://developers.cloudflare.com/network/websockets/ · https://developers.cloudflare.com/realtime/turn/ ·
  https://blog.cloudflare.com/updated-tos
- go2rtc: https://github.com/AlexxIT/go2rtc · https://go2rtc.org/internal/webrtc/ · https://go2rtc.org/internal/api/ ·
  https://github.com/AlexxIT/go2rtc/blob/master/www/README.md · https://github.com/AlexxIT/go2rtc/issues/251 ·
  https://github.com/blakeblackshear/frigate/issues/4623
- Apple Web Push: https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/
- Alerts: https://docs.ntfy.sh/config/ · https://pushover.net/pricing
- Norwegian ISPs / CGNAT: https://kundeservice.altibox.no/hc/no/articles/44230860351121-Gaming-og-interne-IP-adresser ·
  https://www.mtbreiband.no/en/informasjon-cgnat/
