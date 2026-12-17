# Tunnel Provider Development

This guide documents the existing provider architecture. It does not add a
provider or promise availability of a third-party free service. Terms, limits,
anonymous modes and host keys can change; recheck the official provider source
and run a controlled test before enabling a new or changed mode.

## Existing provider structure

`providers/base.py` defines the common tunnel interface. `providers/registry.py`
maps stable provider IDs to classes and metadata; unknown IDs fail closed.
Cloudflare is the default for new and legacy sites.

| Provider ID | Implementation | Client |
| --- | --- | --- |
| `cloudflare` | `providers/cloudflare.py` | Existing `cloudflared.exe` |
| `localhost_run` | `providers/localhost_run.py` | Windows OpenSSH Client |
| `pinggy` | `providers/pinggy.py` | Windows OpenSSH Client |
| `serveo` | `providers/serveo.py` | Windows OpenSSH Client |
| `tunnl_gg` | `providers/tunnl_gg.py` | Windows OpenSSH Client |

The four SSH implementations share `providers/ssh_base.py`. It resolves the
system OpenSSH client, builds provider-owned argument lists with the active
site's dynamic `127.0.0.1:<port>`, drains output into bounded queues, and owns
the SSH process through the current session's lifecycle. It does not use
`shell=True`, a user's SSH agent, global SSH configuration, or their global
known-host file.

## Trust and URL handling

- `security/host_keys.py` maintains app-scoped SSH trust material and verifies
  provider keys against the project's pinned fingerprints. A changed key is an
  error; code must not silently accept it or disable strict checking.
- `security/url_validation.py` validates a complete URL token, scheme, host,
  port and provider-specific domain boundary. A prefix extracted from a longer
  attacker-controlled token is not accepted.
- Provider output parsing is not permission to probe an arbitrary URL. Only
  allowlisted tunnel hosts reach the universal HTTPS Health Check.
- `core/health_check.py` verifies TLS, expected status and the unique session
  body. A provider warning/interstitial page is not treated as the website.
- Provider-specific headers are returned by the provider contract and are used
  only for the provider's documented behavior. They must not be added as a way
  to bypass an undocumented access or anti-abuse control.
- Diagnostics redact sensitive URL components and are retained in bounded
  queues/files.

## Provider-specific considerations

- Cloudflare Quick Tunnels use the existing Cloudflared manager and selectable
  Automatic, QUIC or HTTP/2 transport. The downloaded binary is accepted only
  after trusted release metadata and SHA-256 verification.
- localhost.run, Pinggy, Serveo and Tunnl.gg use the system Windows OpenSSH
  Client. OpenSSH Client may be an optional Windows feature; OpenSSH Server is
  not required. The application does not install it or open inbound ports.
- Anonymous SSH modes use temporary public URLs. Reconnection can produce a
  different address, and provider limits or browser warning pages may apply.
- Serveo's anonymous mode has a privacy warning because its generated host can
  expose the source public IP. Keep the user's acknowledgement step.
- Tunnl.gg is configured for the anonymous random URL mode; account-linked
  stable-address mode is outside this application's supported configuration.

Official sources currently listed in the README include:

- Cloudflare: <https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/>
- localhost.run: <https://localhost.run/docs/>
- Pinggy: <https://pinggy.io/docs/>
- Serveo: <https://serveo.net/docs/>
- Tunnl.gg: <https://tunnl.gg/docs>

## Adding a provider in a future release

1. Confirm the provider's current anonymous mode and terms from its official
   documentation. Confirm it requires no account, payment, token, or extra
   client if those remain product requirements.
2. Verify the published SSH host key fingerprint through an official source;
   do not turn off host-key verification.
3. Implement a focused provider module on the shared base. Use only a fixed,
   documented reverse-forward command for the session's current loopback port.
4. Add exact output fixtures, strict public-host URL tests, failure
   classification and provider metadata. Update the registry only after the
   security and behavior tests pass.
5. Test the public Health Check and root route with `example_site`, then verify
   STOP, process ownership and local port cleanup. Record a live test separately
   from mock results and update the README/CHANGELOG with measured facts.

Do not add automatic provider selection, failover, account setup, user-supplied
SSH arguments, extra SSH clients or retry loops intended to bypass provider
limits.
