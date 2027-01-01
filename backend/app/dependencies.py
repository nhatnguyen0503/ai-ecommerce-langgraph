from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from app.agent.refund.runtime import AgentRuntime
from app.config import get_settings
from app.database import get_db
from app.models import User
from app.rate_limit import RateLimiter
from app.repositories.chat_repository import ChatRepository
from app.repositories.order_repository import OrderRepository
from app.repositories.user_repository import UserRepository
from app.security import InvalidTokenError, decode_access_token
from app.services.auth_service import AuthService
from app.services.chat_service import ChatService
from app.services.order_service import OrderService


def get_order_repository(db: Annotated[Session, Depends(get_db)]) -> OrderRepository:
    """Dependency to provide an instance of OrderRepository."""
    return OrderRepository(db)


def get_order_service(
    repo: Annotated[OrderRepository, Depends(get_order_repository)],
) -> OrderService:
    """Dependency to provide an instance of OrderService."""
    return OrderService(repo, window_days=get_settings().return_window_days)


def get_user_repository(db: Annotated[Session, Depends(get_db)]) -> UserRepository:
    """Dependency to provide an instance of UserRepository."""
    return UserRepository(db)


def get_auth_service(repo: Annotated[UserRepository, Depends(get_user_repository)]) -> AuthService:
    """Dependency to provide an instance of AuthService."""
    return AuthService(repo)


def get_agent_runtime(request: Request) -> AgentRuntime:
    """The graph and LLM created at startup. Tests override this with fakes."""
    runtime: AgentRuntime = request.app.state.agent
    return runtime


AgentRuntimeDep = Annotated[AgentRuntime, Depends(get_agent_runtime)]


def get_chat_service(
    db: Annotated[Session, Depends(get_db)],
    orders: Annotated[OrderService, Depends(get_order_service)],
    runtime: AgentRuntimeDep,
) -> ChatService:
    return ChatService(ChatRepository(db), orders, runtime)


ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
# Reads "Authorization: Bearer <token>"; if the header is missing it returns 401
# by itself. tokenUrl tells Swagger's "Authorize" button where to log in.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


def _credentials_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)],
    repo: Annotated[UserRepository, Depends(get_user_repository)],
) -> User:
    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])
    except (InvalidTokenError, ValueError):
        raise _credentials_error() from None
    user = repo.get_by_id(user_id)
    if user is None or not user.is_active:
        raise _credentials_error()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Admin privileges required"
        )
    return user


AdminUser = Annotated[User, Depends(require_admin)]

# 5 login attempts per minute per (client IP, email).
login_limiter = RateLimiter(max_attempts=5, window_seconds=60)
# Per email, whatever the client IP: X-Forwarded-For can be forged, so the
# IP-based limit alone does not stop guessing one account's password.
login_email_limiter = RateLimiter(max_attempts=10, window_seconds=15 * 60)


def limit_login_attempts(
    request: Request,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
) -> None:
    client_ip = request.client.host if request.client else "unknown"
    email = form.username.strip().lower()
    retry_after = login_limiter.hit(f"{client_ip}:{email}") or login_email_limiter.hit(email)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Try again later.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )


# 20 chat turns per minute per user: enough for a person, stops a script from
# using up the LLM quota of the public demo.
chat_limiter = RateLimiter(max_attempts=20, window_seconds=60)


def limit_chat(user: CurrentUser) -> None:
    retry_after = chat_limiter.hit(f"user:{user.id}")
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many messages. Please wait a moment.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )
