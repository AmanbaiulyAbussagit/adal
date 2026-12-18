"""Compare an independently scanned campaign with its published JSON, never HTML."""
from __future__ import annotations

import json
from typing import Any

from .protocol import campaign_id
from .tally import State, tally


def snapshot(backend, wallet: str, cid: str, own: list[str]) -> State:
    """Don't label an accounting discrepancy while the wallet is changing height."""
    before = backend.sync(wallet)
    history = backend.history(wallet)
    balance = backend.balance_zat(wallet)
    after = backend.sync(wallet)
    ready = (before == after and after.get('synced') is True and after.get('height') is not None
             and not after.get('pending_enhancements'))
    return tally(history, cid=cid, tip_height=before.get('height'), own_addresses=own,
                 balance_zat=balance, enhanced_through=before.get('enhanced_through'), synced=ready)


def compare(local: State, remote: Any, *, ufvk: str, address: str, network: str, slug: str) -> tuple[int, str]:
    """Exit 0 = same typed JSON, 3 = differing evidence, 4 = unavailable/incomplete."""
    if not isinstance(remote, dict) or remote.get('error'):
        return 4, 'INCONCLUSIVE: remote node unavailable'
    campaign, state = remote.get('campaign'), remote.get('state')
    if not isinstance(campaign, dict) or not isinstance(state, dict) or network not in ('main', 'test', 'regtest'):
        return 4, 'INCONCLUSIVE: invalid response or network'
    expected = {'cid': campaign_id(ufvk), 'address': address, 'ufvk': ufvk, 'slug': slug}
    if (local.cid != expected['cid'] or remote.get('network') != network
            or any(campaign.get(k) != v for k, v in expected.items())):
        return 3, 'MISMATCH: campaign identity, network or address'
    if (not local.synced or not local.balance_checked or local.tip_height is None
            or state.get('synced') is not True or state.get('balance_checked') is not True
            or local.tip_height != state.get('tip_height')):
        return 4, 'INCONCLUSIVE: pending data or different scan heights; retry after sync'
    ours = local.to_dict()
    # Serialize each field: unlike Python == this distinguishes false, 0 and 0.0.
    changed = [k for k in ours if k not in state or json.dumps(ours[k], sort_keys=True)
               != json.dumps(state[k], sort_keys=True)]
    if state.keys() - ours.keys():
        changed.append('unexpected fields')
    if campaign.get('verified') is not local.is_verified(slug):
        changed.append('verified')
    if changed:
        return 3, 'MISMATCH: ' + ', '.join(changed)
    return 0, f'MATCH: campaign identity and full API tally at height {local.tip_height} (not HTML or metadata).'
