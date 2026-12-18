import logging
import os
import hashlib
import re
from typing import Optional, Union

from django.conf import settings
from django.db.models import CharField, Expression, F, Func, Q, QuerySet, Value
from django.db.models.functions import Concat, Lower
from django.utils.module_loading import import_string
from rest_framework.exceptions import APIException

from accesses.models import Profile
from accesses.services.accesses_syncer import AccessesSynchronizer
from admin_cohort.apps import AdminCohortConfig

logger = logging.getLogger(__name__)

_ACCENTED = "ÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜÝàáâãäåçèéêëìíîïñòóôõöùúûüýÿ"
_UNACCENTED = "AAAAAACEEEEIIIINOOOOOUUUUYaaaaaaceeeeiiiinooooouuuuyy"
_LIGATURES = (("Œ", "OE"), ("œ", "oe"), ("Æ", "AE"), ("æ", "ae"))
_NOT_LETTERS_NOR_DIGITS = "[^a-z0-9]"


def normalize_name(name: str) -> str:
    name = name.translate(str.maketrans(_ACCENTED, _UNACCENTED))
    for ligature, letters in _LIGATURES:
        name = name.replace(ligature, letters)
    return re.sub(_NOT_LETTERS_NOR_DIGITS, "", name.lower())


def normalized_name_expression(expression: Union[Expression, F]) -> Expression:
    expression = Func(expression, Value(_ACCENTED), Value(_UNACCENTED), function="TRANSLATE", output_field=CharField())
    for ligature, letters in _LIGATURES:
        expression = Func(expression, Value(ligature), Value(letters), function="REPLACE", output_field=CharField())
    return Func(Lower(expression), Value(_NOT_LETTERS_NOR_DIGITS), Value(""), Value("g"), function="REGEXP_REPLACE", output_field=CharField())


class UsersService:
    def validate_user_data(self, data: dict):
        self.check_fields_against_regex(data=data)
        if "password" in data:
            data["password"] = self.hash_password(data["password"])

    @staticmethod
    def check_fields_against_regex(data: dict) -> None:
        firstname = data.get("firstname")
        lastname = data.get("lastname")
        email = data.get("email")

        assert all(f and isinstance(f, str) for f in (firstname, lastname, email)), "Basic info fields must be strings"

        name_regex = re.compile(r"^[\wÀ-ÖØ-öø-ÿ' -]*$")
        email_regex = re.compile(settings.EMAIL_REGEX)

        if firstname and lastname and not name_regex.match(f"{firstname + lastname}"):
            raise ValueError("Invalid firstname/lastname: may contain only letters and `'-`")
        if email and not email_regex.match(email):
            raise ValueError(f"Invalid email address {email}: may be only alphanumeric or contain `@_-.`")

    @staticmethod
    def hash_password(password: str) -> str:
        if password is not None:
            return hashlib.sha256(password.encode("utf-8")).hexdigest()
        raise ValueError("Password cannot be None")

    @staticmethod
    def setup_profile(data: dict) -> None:
        user_id = data.get("username")
        Profile.objects.create(user_id=user_id, is_active=True)
        if os.environ.get("SYNC_USER_ACCESSES", False):
            AccessesSynchronizer().sync_accesses(target_user=user_id)

    @staticmethod
    def filter_exact_match(queryset: QuerySet, term: str) -> QuerySet:
        name = normalize_name(term)
        if not name:
            return queryset.none()
        term = term.strip()
        return (
            queryset.annotate(
                lastname_key=normalized_name_expression(F("lastname")),
                first_last_key=normalized_name_expression(Concat(F("firstname"), Value(" "), F("lastname"), output_field=CharField())),
                last_first_key=normalized_name_expression(Concat(F("lastname"), Value(" "), F("firstname"), output_field=CharField())),
            )
            .filter(
                Q(username__iexact=term) | Q(email__iexact=term) | Q(lastname_key=name) | Q(first_last_key=name) | Q(last_first_key=name)
            )
            .order_by("lastname", "firstname", "username")
        )

    @staticmethod
    def try_hooks(username: str) -> Optional[dict]:
        check_identity_hooks = AdminCohortConfig.HOOKS.get("USER_IDENTITY", [])
        for check_identity_hook in check_identity_hooks:
            try:
                check_user_identity = import_string(check_identity_hook)
                user_identity = check_user_identity(username=username)
                if user_identity is not None:
                    return user_identity
            except ImportError as e:
                logger.error(f"[User Identity Check] hook improperly configured: {str(e)}")
            except APIException as e:
                logger.error(f"[User Identity Check] Error: {str(e)}")
                continue
        logger.error("[User Identity Check] All hooks failed. Review or remove them")
        return None


users_service = UsersService()
