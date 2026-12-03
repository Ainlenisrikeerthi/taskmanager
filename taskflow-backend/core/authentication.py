import base64
import binascii

import jwt
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import User


class BearerJWTAuthentication(BaseAuthentication):
    def authenticate(self, request):
        header = request.headers.get("Authorization", "")
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise AuthenticationFailed("Invalid authorization header.")
        try:
            secret = settings.JWT_SECRET.encode()
            keys = [secret]
            try:
                decoded_secret = base64.b64decode(secret, validate=True)
                if decoded_secret != secret:
                    keys.append(decoded_secret)
            except (binascii.Error, ValueError):
                pass
            payload = None
            for key in keys:
                try:
                    payload = jwt.decode(parts[1], key, algorithms=["HS256"])
                    break
                except jwt.InvalidSignatureError:
                    continue
            if payload is None:
                raise AuthenticationFailed("Invalid or expired token.")
            user = User.objects.get(email=payload["sub"].lower())
        except (jwt.PyJWTError, KeyError, User.DoesNotExist) as exc:
            raise AuthenticationFailed("Invalid or expired token.") from exc
        return user, parts[1]

    def authenticate_header(self, request):
        return "Bearer"
