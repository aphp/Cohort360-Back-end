# Feature flags

A feature flag is a switch that opens or closes a feature of Cohort360 visible to the user, without a new deployment.
Admins manage the flags from the `Fonctionnalités` screen of the Portail Admin, separately in each environment.

## What is a feature flag

| Type        | Purpose                                                                       | Lifetime                                                      |
|-------------|-------------------------------------------------------------------------------|---------------------------------------------------------------|
| `Permanent` | Open or close a feature durably, depending on the needs                       | Stays in the code                                             |
| `Temporary` | Release a new feature: pilot with a few users, then open it to all            | Removed from the code once the feature is open to all users   |

URLs, secrets, numeric thresholds (export limits, for example) and technical settings of an environment are **not** feature flags:
they stay in the configuration.

## How it works

A flag (`FeatureFlag`) has a unique `key`, a `label` and a `description` shown on the screen, a type (`is_temporary`),
a state (`enabled`) and an audience (`audience`):

- disabled: closed to all users, whatever its audience;
- enabled with the `ALL_USERS` audience: open to all users;
- enabled with the `USER_LIST` audience: open only to the users of its list (`FeatureFlagUser`), so to no one while the list is empty.

Each change made from the screen (state, audience, user added or removed) writes a row in `FeatureFlagHistory` with its author.

Cohort360 calls `GET /feature-flags/enabled/` once when a page loads, and gets the keys of the flags open to the connected user.
The `Fonctionnalités` screen uses the other routes of `/feature-flags/` (see the Swagger, tag "Feature flags").

## Add a flag

1. Choose a key that was never used, not even by a removed flag: two features sharing a key would be mistaken for one in the history.
2. Write a data migration in `feature_flags/migrations/` with `create_feature_flag`:

    ```python
    from django.db import migrations

    from feature_flags.migration_helpers import create_feature_flag, rollback_feature_flag_creation


    def create_flag(apps, schema_editor):
        create_feature_flag(
            apps,
            key="someFeature",
            label="Some feature",
            description="What the feature changes for the user",
            is_temporary=True,
        )


    def rollback_flag(apps, schema_editor):
        rollback_feature_flag_creation(apps, key="someFeature")


    class Migration(migrations.Migration):
        dependencies = [("feature_flags", "000N_previous_migration")]
        operations = [migrations.RunPython(code=create_flag, reverse_code=rollback_flag)]
    ```

3. The flag is created closed. After the deployment, admins open it from the screen of each environment.
4. For a temporary flag, create the cleanup ticket at the same time: it removes the flag once the feature is open to all users.

## Fill a user list from a file

User lists are filled from the screen. To add many users at once (for example to take over the lists of the configuration of the front),
run in the environment:

```bash
python manage.py import_feature_flag_users someFeature users.txt --dry-run   # shows what would be done
python manage.py import_feature_flag_users someFeature users.txt
```

The file holds one username per line. It holds real identifiers: never store it in the repository.
Users already in the list are kept, unknown or deleted users are reported and skipped.
The state and the audience of the flag are not changed, and no history is written: the import is traced in the logs, with the key of the flag and the number of users added.

## Remove a temporary flag

1. Remove from the front the code that reads the flag: the feature becomes always visible.
2. Write a data migration with `remove_feature_flag` (and `rollback_feature_flag_removal` as its reverse).
   The flag leaves the screen and is closed to all users. It is not really deleted: its history is kept and its key is never reused.

## Rules for the migrations

- Always use the helpers of `feature_flags/migration_helpers.py`, so that flags are always added and removed the same way.
- The `rollback_...` helpers are only the `reverse_code` of a migration: Django calls them when this migration is rolled back.
  To remove a flag that is no longer used, always use `remove_feature_flag`, never `rollback_feature_flag_creation`.
- Never write user lists in a migration: they hold real identifiers and the repository is public. Lists are filled from the screen.
- Never write history: the history only records the changes made from the screen.
- Never set values specific to an environment: a migration runs the same way everywhere. Each environment sets its values from the screen.

## Good to know

- Only full admins and users with the right `right_manage_feature_flags` manage the flags, also on direct API calls.
- Copying a database from one environment to another also copies its flags and their lists.
