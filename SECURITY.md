# Security

Please report vulnerabilities privately via [GitHub security advisories](https://github.com/glin93/HubRelay/security/advisories/new). Do not include real tokens, personal data or private snapshots. For non-sensitive bugs, use a GitHub issue.

## Trust boundaries

- Confirm the repository owner and the expected revision. A valid digest says nothing about the safety of model code. Audit a snapshot before loading code or deserializing an untrusted format.
- A witness key authenticates a statement. A mirror's discovery document introduces routers. Neither grants access or redistribution rights. Verify witness keys independently.
- Sharing is explicit. Without an allowlist, reachable clients can request selected files. Keep snapshots immutable and keep private keys and SDK stores outside shared directories.
- Peers, mirrors and discovery services can learn network and request metadata. WAN mode is experimental. It has not undergone an independent security audit.
- Treat the local Core bearer secret like a password. Never proxy this API to a public interface or share a launch URL. Use read-only hub tokens whenever possible.
- Preview binaries use ad hoc signatures on macOS. Compare the SHA-256 before execution using a trusted tool and an independently obtained reference. No production release trust root has been established.
