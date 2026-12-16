class UserAlreadyInList(Exception):
    """The user is already in the list of the flag: a duplicate is refused"""


class UserNotInList(Exception):
    """The user to remove is not in the list of the flag"""
