# TV Exit Gateway

Route a TV (or any single LAN device you can SSH into) through Tailscale exit
nodes of your choice, controlled from Home Assistant.

Built for TVs whose kernels cannot run Tailscale exit nodes themselves. A
rooted LG webOS TV, for example, has a TUN device but no policy routing
(`ip rule` → `Operation not supported`), so `tailscale set --exit-node` can
never move its traffic. This project moves the Tailscale part off the TV.

## How it works

```
 TV ──default route──▶ 192.168.8.250 (macvlan, netns "tvgw" inside the add-on)
                          │  NAT + MSS clamp, dnsmasq for DNS
                          ▼
                       tailscaled (own tailnet node, own state)
                          │  --exit-node=<chosen> --exit-node-allow-lan-access
                          ▼
                       exit node ──▶ internet
```

* **Add-on (`tv_exit_gateway/`)** runs a second, isolated `tailscaled` in its
  own network namespace with a dedicated LAN IP. Home Assistant's own traffic,
  and the regular Tailscale add-on, are untouched.
* It SSHes into the TV and points the TV's default route (and DNS, via DNAT)
  at that IP, or back at the router. The TV only needs `ip` and
  `iptables -t nat` with DNAT.
* A reconcile loop (default every 15 s) reapplies the route after TV reboots
  or DHCP renewals, fails over between the selected exit nodes, and checks the
  public IP actually seen through the tunnel.
* **Fail-open:** if no selected exit node works, the TV goes back to the router
  and the state says why. It never leaves the TV offline.
* **Integration (`custom_components/tv_exit_gateway/`)** gives Home Assistant:

| Entity | Purpose |
|---|---|
| `switch.…_route_tv_via_exit_node` | On: TV goes through the gateway. Off: normal route. |
| `select.…_exit_node` | `Auto` (failover in configured order) or pin one node |
| `sensor.…_gateway_state` | starting / disabled / active / degraded / needs_login / error, with `message` and `auth_url` attributes |
| `sensor.…_active_exit_node` | Node currently in use |
| `sensor.…_public_ip`, `sensor.…_public_ip_country` | What the internet sees |
| `binary_sensor.…_tv_routed_via_gateway`, `…_tv_reachable`, `…_tv_access_problem` | TV side status |
| `update.…_tailscale` | Gateway's Tailscale version; *Install* updates it |
| `switch.…_tailscale_auto_update` | Let the add-on install new Tailscale releases itself |

The add-on also has a **page in the sidebar** (Ingress) with the same controls
plus exit-node ordering, the Tailscale login link, the TV key install and the
add-on's settings. The add-on stores the exit-node selection; the page and the
integration both edit it.

### Tailscale updates

The image ships one Tailscale release as a seed. Once a day the add-on checks
`pkgs.tailscale.com/stable`, downloads newer tarballs into `/data`, verifies
them against the published SHA-256, restarts `tailscaled` on the new binaries
and rolls back automatically if it does not come up. On start the newer of the
seed and the downloaded copy is used, so rebuilding the add-on never downgrades.

## Install

1. **Add-on repository:** Settings → Add-ons → Add-on store → ⋮ → Repositories →
   `https://github.com/h33ted/tv-exit-gateway`. Install **TV Exit Gateway**.
2. **Configure** (see [DOCS.md](tv_exit_gateway/DOCS.md)): at least
   `gateway_ip` (a free address outside the router's DHCP pool, with prefix)
   and `tv_host`. Start the add-on.
3. **Tailnet login:** the add-on log (and later the state sensor's `auth_url`)
   shows a login URL, unless you set `tailscale_auth_key`. The new node is
   `tv-exit-gateway`; make sure your ACLs let it use the exit nodes
   (`autogroup:internet`).
4. **TV access:** copy the public key printed in the add-on log into
   `/home/root/.ssh/authorized_keys` on the TV.
5. **Integration:** HACS → Custom repositories → this repo (Integration) →
   install → restart → Settings → Devices & services → Add → *TV Exit Gateway*.
   Choose the exit nodes the TV may use; the order is the failover order.
   Change them later via *Configure*.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy && pytest
```

Unit tests cover selection policy, failover/quarantine, fail-open behaviour,
state persistence, config validation, CLI/status parsing and the generated TV
script. They use fakes for Tailscale, the TV and the egress probe, so no
hardware or root is needed. CI also runs hassfest, HACS validation, the add-on
linter and a test build of the add-on image.

```
tv_exit_gateway/            Home Assistant add-on
  gatewayd/
    config.py               add-on options → validated Config
    netns.py                namespace, macvlan, NAT, MSS clamp
    tailscale.py            tailscaled argv, CLI wrapper, status parsing
    policy.py               pure exit-node selection
    controller.py           reconcile loop, failover, fail-open
    tv.py                   SSH + idempotent route/DNS script for the TV
    probe.py                public IP / country through the tunnel
    procs.py                supervised tailscaled and dnsmasq
    api.py                  local HTTP API for the integration
custom_components/tv_exit_gateway/   HA integration (config flow, entities)
tests/                      pytest suite
```

## Limitations

* IPv4 only. IPv6 is disabled inside the gateway; if your LAN ever gets global
  IPv6, the TV could bypass the gateway over it.
* The Proxmox VM NIC must accept extra MAC addresses (macvlan). If the VM
  firewall has *MAC filter* enabled, disable it for this NIC.
* The HA host itself cannot reach the gateway IP (a macvlan property); the TV
  and every other LAN device can.
* Exit nodes are "fail closed" in Tailscale; switching nodes drops existing
  connections for a moment.
