from backend.database import db
from backend.models.Company import Company


def get_company():
    """Return the singleton company configuration row (id = 1) if configured."""
    return db.session.get(Company, 1)


def upsert_company(*, name, address, latitude=None, longitude=None):
    """Create or update the singleton company record with id = 1."""
    company = get_company()
    if company is None:
        company = Company(id=1, name=name, address=address, latitude=latitude, longitude=longitude)
        db.session.add(company)
    else:
        company.name = name
        company.address = address
        company.latitude = latitude
        company.longitude = longitude
    db.session.flush()
    return company
