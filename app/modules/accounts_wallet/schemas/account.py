"""Account schemas (Pydantic v2): the shapes of the registration API.

Like the wallet schemas, these only describe and check data. Creating the
user, assigning the Customer role, the Active status and the Basic
verification level, and creating the wallet are done by
account_service.register_customer, never by the client.

The request accepts only three fields and forbids any other, so a client can
not send a role, a status, a verification level or an id.

The response is limited to public information: no role, status, internal
verification-level id, block fields, shop or terminal data.
"""


from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.accounts_wallet.schemas.wallet import WalletBalanceResponse


class RegisterCustomerRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    full_name: str = Field(min_length=2, max_length=100)
    phone_number: str = Field(min_length=7, max_length=20)
    email: EmailStr = Field(max_length=100)
    password: str = Field(min_length=8, max_length=128)


class CustomerRegistrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    phone_number: str
    email: str
    verification_level: str
    wallet: WalletBalanceResponse
