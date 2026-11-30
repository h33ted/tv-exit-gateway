# Changelog

## 0.1.1

- Fix start-up on HAOS: set the namespace sysctls through a private /proc mount,
  because Docker mounts /proc/sys read-only.

## 0.1.0

- First release: netns + macvlan gateway, isolated tailscaled, exit-node
  failover with egress checks, fail-open TV steering over SSH, local API.
