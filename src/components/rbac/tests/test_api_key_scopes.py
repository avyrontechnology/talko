from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from src.components.rbac.permission_dependency import TalkoPermissionDependency, key_scope_allows

PERM = "talko:get_leads"


@pytest.mark.parametrize(
    "scopes, allowed",
    [
        ([PERM], True),
        (["talko:*"], True),
        (["*"], True),
        (["talko:other"], False),
        (["obotaai:*"], False),
        ([], False),
        (None, False),
    ],
)
def test_key_scope_matching(scopes, allowed):
    assert key_scope_allows(scopes, PERM) is allowed


async def _call(user):
    request = MagicMock()
    request.state.user = user
    await TalkoPermissionDependency(permission_name=PERM)(request=request, redis_pool=MagicMock(), logger=MagicMock())


@pytest.mark.asyncio
async def test_central_key_with_the_scope_is_allowed():
    await _call({"is_api_key_auth": True, "partner_id": "p", "audiences": ["talko"], "scopes": [PERM]})


@pytest.mark.asyncio
async def test_central_key_missing_the_scope_is_denied():
    with pytest.raises(HTTPException) as exc:
        await _call({"is_api_key_auth": True, "partner_id": "p", "audiences": ["talko"], "scopes": ["talko:x"]})
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_central_key_with_no_scopes_is_denied():
    with pytest.raises(HTTPException) as exc:
        await _call({"is_api_key_auth": True, "partner_id": "p", "audiences": ["talko"], "scopes": []})
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_legacy_key_without_audiences_still_bypasses():
    await _call({"is_api_key_auth": True, "partner_id": "p"})
