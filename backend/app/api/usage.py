from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from app.logger.account_logging import log_event


router = APIRouter()
MAX_USER_ID = 2**64 - 1
Price = Annotated[Decimal, Field(ge=0, le=1_000_000, decimal_places=6, allow_inf_nan=False)]


class AccountChanges(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool | None = None
    daily_limit: int | None = Field(default=None, ge=1, le=1_000_000_000)

    @model_validator(mode='after')
    def check_fields(self):
        if not self.model_fields_set or ('enabled' in self.model_fields_set and self.enabled is None):
            raise ValueError('请指定账号状态或每日额度')
        return self


class ModelPrice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=200)
    input_price: Price | None
    output_price: Price | None

    @model_validator(mode='after')
    def check_rates(self):
        if (self.input_price is None) != (self.output_price is None):
            raise ValueError('输入与输出单价须同时设置或清空')
        return self


async def require_admin(request: Request):
    if request.state.user.role != 'admin':
        raise HTTPException(403, '此操作需要管理员权限')


@router.get('/usage')
def usage_report(request: Request, days: int = Query(7, ge=1, le=90),
                 account_id: int | None = Query(None, ge=0, le=MAX_USER_ID)):
    user = request.state.user
    if account_id is None:
        account_id = user.id
    if account_id != user.id and user.role != 'admin':
        raise HTTPException(403, '只能查看自己的用量')
    try:
        return request.app.state.usage.report(account_id, days)
    except LookupError:
        raise HTTPException(404, '账号不存在') from None


@router.get('/admin/overview', dependencies=[Depends(require_admin)])
async def overview(request: Request):
    status = request.app.state.chat.status()
    data = await run_in_threadpool(request.app.state.usage.overview)
    return {**status, **data}


@router.patch('/admin/accounts/{account_id}', dependencies=[Depends(require_admin)])
def change_account(request: Request, changes: AccountChanges, account_id: int = Path(ge=1, le=MAX_USER_ID)):
    try:
        account = request.app.state.usage.update_account(account_id, changes.model_dump(exclude_unset=True))
    except LookupError:
        raise HTTPException(404, '账号不存在') from None
    except PermissionError:
        raise HTTPException(403, '无法停用管理员账号') from None
    if not account['enabled']:
        request.app.state.auth.revoke_sessions(account_id, account['username'])
    log_event('admin_account_updated', system=True, user_id=account_id, enabled=account['enabled'])
    return account


@router.put('/admin/prices', dependencies=[Depends(require_admin)])
def save_price(request: Request, price: ModelPrice):
    try:
        return request.app.state.usage.set_price(**price.model_dump())
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
