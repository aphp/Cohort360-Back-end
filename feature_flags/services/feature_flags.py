from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet

from accesses.models import Access
from accesses.services.accesses import accesses_service
from admin_cohort.models import User
from feature_flags.exceptions import UserAlreadyInList, UserNotInList
from feature_flags.models import Audience, FeatureFlag, FeatureFlagHistory, FeatureFlagUser, HistoryAction

# The history action written for each value a field can be set to from the screen
CHANGE_ACTIONS: dict[str, dict[object, HistoryAction]] = {
    "enabled": {True: HistoryAction.ENABLED, False: HistoryAction.DISABLED},
    "audience": {Audience.ALL_USERS: HistoryAction.OPENED_TO_ALL, Audience.USER_LIST: HistoryAction.RESTRICTED_TO_LIST},
}


class FeatureFlagsService:
    @staticmethod
    def with_last_change(flags: QuerySet) -> QuerySet:
        """Flags with their latest history row in `last_changes` (a list of at most one row), in two queries whatever the number of flags"""
        latest_rows = (
            FeatureFlagHistory.objects.all()
            .select_related("author")
            # DISTINCT ON keeps the first row of each flag: the most recent one
            .order_by("flag_id", "-insert_datetime", "-id")
            .distinct("flag_id")
        )
        return flags.prefetch_related(Prefetch("history", queryset=latest_rows, to_attr="last_changes"))

    @staticmethod
    @transaction.atomic
    def update_flag(flag: FeatureFlag, changes: dict, author: User) -> FeatureFlag:
        """
        Applies the state and audience changes and writes one history row per field that really changed, all or nothing.
        A value equal to the current one is not a change: no history row is written for it.
        """
        # locked so that two admins changing the same flag at once do not both compare to the same old value
        flag = FeatureFlag.objects.select_for_update().get(pk=flag.pk)
        changed_fields = [field for field, value in changes.items() if getattr(flag, field) != value]
        if not changed_fields:
            return flag
        for field in changed_fields:
            setattr(flag, field, changes[field])
        flag.save()
        for field in changed_fields:
            FeatureFlagHistory.objects.create(flag=flag, action=CHANGE_ACTIONS[field][changes[field]], author=author)
        return flag

    @staticmethod
    def list_users(flag: FeatureFlag) -> QuerySet:
        """
        Users in the list of the flag, with `has_active_access`: an active profile with an access valid today,
        the rule of the `with_access` filter of /users/. Someone added while having an access may have lost it since.
        """
        active_access = Access.objects.filter(accesses_service.q_access_is_valid(), profile__is_active=True, profile__user=OuterRef("user"))
        users = flag.users.select_related("user").annotate(has_active_access=Exists(active_access))
        # the username breaks ties between namesakes, so that the pagination never shows a user on two pages
        return users.order_by("user__lastname", "user__firstname", "user__username")

    @staticmethod
    @transaction.atomic
    def add_user(flag: FeatureFlag, user: User, author: User) -> FeatureFlagUser:
        """Adds the user to the list of the flag with its history row; a duplicate is refused"""
        try:
            # savepoint: the unique constraint also catches two admins adding the same user at once
            with transaction.atomic():
                flag_user = FeatureFlagUser.objects.create(flag=flag, user=user)
        except IntegrityError as e:
            raise UserAlreadyInList(f"User `{user.username}` is already in the list of flag `{flag.key}`") from e
        FeatureFlagHistory.objects.create(flag=flag, action=HistoryAction.USER_ADDED, user=user, author=author)
        return flag_user

    @staticmethod
    @transaction.atomic
    def remove_user(flag: FeatureFlag, user: User, author: User) -> None:
        """Removes the user from the list of the flag with its history row"""
        deleted_count, _ = FeatureFlagUser.objects.filter(flag=flag, user=user).delete()
        if not deleted_count:
            raise UserNotInList(f"User `{user.username}` is not in the list of flag `{flag.key}`")
        FeatureFlagHistory.objects.create(flag=flag, action=HistoryAction.USER_REMOVED, user=user, author=author)

    @staticmethod
    def enabled_keys(user: User) -> list[str]:
        """
        Keys of the flags open to the user, the only rule deciding whether a feature is shown in Cohort360:
        a disabled flag is closed to all, an enabled one is open to all users
        or, in user list mode, only to the users of its list, so to no one when the list is empty.
        """
        in_list = FeatureFlagUser.objects.filter(flag=OuterRef("pk"), user=user)
        open_to_user = Q(audience=Audience.ALL_USERS) | (Q(audience=Audience.USER_LIST) & Exists(in_list))
        return list(FeatureFlag.objects.filter(enabled=True).filter(open_to_user).order_by("key").values_list("key", flat=True))


feature_flags_service = FeatureFlagsService()
