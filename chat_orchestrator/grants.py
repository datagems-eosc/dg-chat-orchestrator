"""Dataset context grants: which selected datasets the caller may ask about.

Answering a question reads a dataset's content (its tables, from the storage or its
database, and passages from cross-dataset discovery), and only the answer is
returned, as a content search does. So, as in cross-dataset discovery, a dataset can
be used when the caller holds ``dg_ds-search`` or ``dg_ds-power-search`` on it
(datagems-eosc/dg-feature-tracking#8, A4).

DMM alone is not enough: it returns a dataset's profile to callers who hold no grant
on it, and this service then reads the files itself.

Callers with ``dg_admin`` or ``dg_system`` hold no context grants and are not checked.
``dg_dataset-curator`` covers processing, not search, so curators need a grant like
any user. With authentication off (local runs) nothing is checked.
"""

from uuid import UUID

from chat_orchestrator.auth import Caller
from chat_orchestrator.clients.gateway import GatewayClient

ANY_DATASET_ROLES = frozenset({"dg_admin", "dg_system"})
ANSWER_GRANTS = frozenset({"dg_ds-search", "dg_ds-power-search"})


def checks_grants(caller: Caller) -> bool:
    """Whether the caller's dataset grants must be checked."""
    if caller.claims is None:
        return False
    roles = set((caller.claims.get("realm_access") or {}).get("roles") or [])
    return not roles & ANY_DATASET_ROLES


async def denied_datasets(
    caller: Caller, dataset_ids: list[UUID], gateway: GatewayClient
) -> list[UUID]:
    """The selected datasets the caller may not ask about, in request order.

    Raises ``GatewayError`` when the grants cannot be read: a Gateway outage is not
    reported as missing permissions.
    """
    if not checks_grants(caller):
        return []
    grants = await gateway.dataset_grants(dataset_ids, caller.token)
    return [d for d in dataset_ids if not grants.get(d, set()) & ANSWER_GRANTS]
