# Changelog

## 0.3.0

- Status and configuration page in the Home Assistant sidebar (Ingress):
  routing, exit-node selection and order, Tailscale login, updates, TV access,
  read-only add-on settings. Security rating 4 -> 6.
- Tailscale now updates itself: a daily check against pkgs.tailscale.com,
  SHA-256 verified downloads kept in /data, restart with automatic rollback.
  Toggle on the page or with the new Home Assistant switch; manual update via
  the page or the new update entity. The image's bundled release is only the seed.
- The add-on is the single source of truth for the exit-node selection.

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
