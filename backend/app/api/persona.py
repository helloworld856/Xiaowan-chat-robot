import urllib.parse
from fastapi import APIRouter, Request
from app.persona.loader import persona

router = APIRouter()


@router.get("/persona")
def get_persona(request: Request):
    base_url = str(request.base_url)
    bot_avatar_url = urllib.parse.urljoin(base_url, '/'.join(["avatars", persona.BOT_AVATAR]))
    user = request.state.user
    profile = request.app.state.profile.get(user.id, user.username)
    user_avatar_url = urllib.parse.urljoin(base_url, profile.avatar_url)

    return {
        "BOT_AVATAR": bot_avatar_url,
        "BOT_NAME": persona.BOT_NAME,
        "USER_AVATAR": user_avatar_url,
    }
