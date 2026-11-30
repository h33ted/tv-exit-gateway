# Changelog

## 0.2.1

- Ship a custom AppArmor profile instead of disabling AppArmor
  (security rating 2 -> 4).

## 0.2.0

- New API `POST /api/tv/install-key`: log in once with the TV password and
  authorise the gateway's SSH key (password never stored).
- TV status reports `auth_failed`; TV errors are now logged when they change.

## 0.1.1

- Fix start-up on HAOS: set the namespace sysctls through a private /proc mount,
  because Docker mounts /proc/sys read-only.

## 0.1.0

- First release: netns + macvlan gateway, isolated tailscaled, exit-node
  failover with egress checks, fail-open TV steering over SSH, local API.
