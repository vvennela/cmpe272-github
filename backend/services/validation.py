"""Input rules shared by account signup, admin APIs, rider APIs, and fleet planning."""
from email_validator import EmailNotValidError, validate_email
from werkzeug.exceptions import BadRequest

NAME_MAX = 100
ADDRESS_MAX = 500
EMAIL_MAX = 254
PASSWORD_MIN, PASSWORD_MAX = 15, 128
LABEL_MAX = 255  # company, location, shuttle, and route names


def is_db_id(value):
    """True for a positive BIGINT identifier supplied as a JSON integer (not bool)."""
    return type(value) is int and 0 < value < 2**63


def parse_id(value, field_name, message=None):
    if not is_db_id(value):
        raise BadRequest(message or f"{field_name} must be a positive integer.")
    return value


def clean_text(value, max_length):
    """Return stripped text within max_length, or None when missing, blank, or too long."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if 0 < len(value) <= max_length else None


def required_text(data, key, max_length, label):
    value = clean_text(data.get(key), max_length)
    if value is None:
        raise BadRequest(f"{label} must be 1 to {max_length} characters.")
    return value


def optional_text(data, key, max_length, label):
    """Blank or missing text becomes None; anything else must be a short enough string."""
    value = data.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    value = clean_text(value, max_length)
    if value is None:
        raise BadRequest(f"{label} must be text of {max_length} characters or fewer.")
    return value


def boolean(data, key):
    value = data[key]
    if not isinstance(value, bool):
        raise BadRequest(f"{key} must be a boolean.")
    return value


def normalize_email(value):
    """Return a lowercase ASCII email or raise ValueError."""
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > EMAIL_MAX:
        raise ValueError("Invalid email")
    try:
        result = validate_email(value.strip(), check_deliverability=False, allow_smtputf8=False)
    except EmailNotValidError as error:
        raise ValueError("Invalid email") from error
    return result.ascii_email.lower()


def valid_password(value):
    """Passwords are never stripped; only their length is constrained."""
    return isinstance(value, str) and PASSWORD_MIN <= len(value) <= PASSWORD_MAX
