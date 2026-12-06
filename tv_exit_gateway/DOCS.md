# TV Exit Gateway: configuration

| Option | Required | Default | Meaning |
|---|---|---|---|
| `gateway_ip` | yes | | Dedicated LAN address for the gateway, with prefix, e.g. `192.168.8.250/24`. Must be unused and outside the router's DHCP pool. |
| `tv_host` | yes | | TV's LAN IP or hostname (give it a DHCP reservation). |
| `tv_ssh_user` | | `root` | SSH user on the TV. |
| `tv_ssh_port` | | `22` | SSH port on the TV. |
| `parent_interface` | | auto | Host NIC for the macvlan. Defaults to the host's default-route interface. |
| `lan_gateway` | | auto | Your router. The TV is pointed back here when routing is off. Defaults to the host's default gateway. |
| `tailscale_hostname` | | `tv-exit-gateway` | Name of the gateway node in your tailnet. |
| `tailscale_auth_key` | | | Optional auth key for unattended login. Without it, use the login URL from the log. |
| `dns_upstreams` | | `1.1.1.1`, `9.9.9.9` | Resolvers the gateway forwards the TV's DNS to. Queries travel through the exit node, so answers match the exit node's location. |
| `api_bind` | | `127.0.0.1` | Address of the local API. Keep loopback unless HA Core runs elsewhere. |
| `api_port` | | `8765` | Port of the local API. |
| `reconcile_interval` | | `15` | Seconds between checks (route on the TV, exit-node health). |
| `probe_interval` | | `60` | Seconds between public-IP checks through the tunnel. |
| `log_level` | | `info` | `debug` also shows tailscaled and dnsmasq output. |

## First start

1. **TV access:** easiest is the integration's *TV access* step: enter the TV's
   root password once and the add-on installs its own key (the password is not
   stored). To do it by hand instead, copy the complete `ssh-ed25519 …` line
   printed in the add-on log into `/home/root/.ssh/authorized_keys` on the TV.
   The TV's host key is pinned on first contact (`/data/ssh/known_hosts`);
   delete that file if the TV is reset.
2. Open the **login URL** from the log to add the gateway to your tailnet.
3. Add the integration and choose exit nodes.

## Sidebar page

Open **TV Gateway** in the sidebar (or *Open web UI* on the add-on page) for
live status, routing, exit-node selection and order, Tailscale login and
updates, and the TV key install. Only Home Assistant's Ingress proxy can reach
it; Home Assistant handles the login.

## Tailscale updates

Tailscale updates itself daily when *Update automatically* is on (default).
Downloads are verified against the SHA-256 published next to each tarball on
pkgs.tailscale.com, and a release whose `tailscaled` fails to start is rolled
back. During a switch the tunnel drops for a few seconds.

## Stopping

On stop the add-on points the TV back at `lan_gateway` and removes its DNS
redirect before shutting down. If the add-on dies hard, the TV keeps routing
through the (now absent) gateway until it renews its DHCP lease or reboots.
Run this to recover by hand:
```sh
ssh root@<tv> 'ip route replace default via <router>; iptables -t nat -F TVEXITGW'
```
