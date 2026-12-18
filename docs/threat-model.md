# Adal trust boundaries

Adal is a reporting tool for a dedicated Zcash account. It cannot enforce spending conditions.

| Boundary | Protection | Remaining exposure / action |
|---|---|---|
| Zcash wallet | A UFVK does not authorize spending. Shielded transfers do not directly reveal a shielded source address. | Publication discloses the account history accessible to that key, not a single transfer. Never register a personal wallet. Outgoing recovery depends on wallet behavior. Transparent inputs or outputs have different visibility. |
| Web origin | Payment QR, memo encoding and vote signing for the donor UI run locally. No third-party script CDN. CSP and escaping defend against untrusted memo text. | A compromised origin can serve different JS or an incorrect payee. Check network, destination, amount and memo in the wallet. IPs, user agent, timing and page URLs can be visible to the host, proxies and logs. No anonymity guarantee. |
| Form submissions | Ordinary donor QR generation makes no API call. | Organizer forms, proof tokens, explicit API calls and demo payment buttons disclose their submitted data. Proof URLs can leak via history and access logs. Disable query/body logging. A signature proof is shareable and links contributions under the same key. |
| Browser storage | A random Ed25519 voting key is scoped to a campaign. Restoration checks its key pair. | localStorage and exported JSON are not encrypted. Losing the key loses that voting identity; copying it allows signatures. Never put wallet secrets in Adal. |
| Wallet RPC | Local regtest processes use isolated generated test credentials. The sending adapter refuses all other networks. | Keep RPC on loopback. Use a separate watch-only instance for public deployments. Never expose a funded spending wallet. The local regtest buttons deliberately let visitors direct valueless funds. |
| Chain and tally | Organizer tags require a wallet spend. Votes bind campaign, proposal, option and sequence. Bad signatures and old sequences do not count. | An organizer can fund its own influence. A valid spending tag does not prove delivery, identity, honesty or any promised future action. A receipt digest only commits to bytes. |
| Reconciliation | A before/after synchronization check gates balance verification. A separate scanner compares all computed JSON fields, including expenses, messages, amounts and option text. | Same height is not a chain hash. Reorgs, unsupported wallet behavior, synchronization gaps and dust can affect results. Retry before acting. A malicious server can send different HTML and API responses. Compare with a trusted local checkout. |
| Metadata | SQLite holds the campaign description and registration details. Rates are optional, server-side, timestamped and discarded after 30 minutes. | Descriptions, charity identity, reports, human explanations and fiat quotes are not authenticated by consensus. CoinGecko sees server requests, not the individual donation. |

Never publish wallet folders, RPC credentials, browsing profiles or backups. The demo uses locally generated
regtest coins only. Security and correctness tests cover specific scenarios; they do not constitute an audit.
