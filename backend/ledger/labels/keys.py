"""Keep stored normalized keys in step with the normalizer (spec §6)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger.models import Account, AppSetting, Transaction
from ledger.normalize import NORMALIZER_VERSION, normalize_description, normalize_match_key

VERSION_KEY = "normalizer_version"


def refresh_if_stale(session: Session) -> int:
    """Recompute every row's normalized_key, and every loan's payment match key, when the
    normalizer changed since the last run, so stored keys still prefix the rows they name
    (FEAT-0018). Returns the number of rows whose key changed. Commits."""
    setting = session.get(AppSetting, VERSION_KEY)
    if setting is not None and setting.value == str(NORMALIZER_VERSION):
        return 0
    changed = 0
    for txn in session.scalars(select(Transaction)):
        key = normalize_description(txn.raw_description)
        if key != txn.normalized_key:
            txn.normalized_key = key
            changed += 1
    for acct in session.scalars(select(Account).where(Account.payment_match_key.is_not(None))):
        assert acct.payment_match_key is not None
        acct.payment_match_key = normalize_match_key(acct.payment_match_key)
    if setting is None:
        session.add(AppSetting(key=VERSION_KEY, value=str(NORMALIZER_VERSION)))
    else:
        setting.value = str(NORMALIZER_VERSION)
    session.commit()
    return changed
