# -*- coding: utf-8 -*-
"""The PINT-AE specification profile: the ONE place the specification version, identifiers and constants live.

Why a profile and not constants scattered through the code: the official Schematron was revised six times in the first
eighteen months (1.0.0 → 1.0.5), so a new release must be "add a profile and a resource folder", not a code search. A
guard test (tests/test_resources.py) fails if the version or the specification identifier appears anywhere in ``lib/``
outside this file. The version actually used is stored on every e-invoice (``spec_version``) so a document can always
be traced to the exact rules it was built and validated against.

The resources under ``resources/pint_ae/<version>/`` are UNMODIFIED copies of the official files; ``MANIFEST.txt``
records the sha256 of every one and the source archive's sha256, and :func:`verify_resources` proves they still match.
They are the compliance source of truth: where this engine needs a rule the official files do not contain, the rule is
labelled ``NCOLLECTION:`` and never presented as official (see lib/upstream.py for the discrepancies found in the
official files).
"""

import hashlib
import os
from dataclasses import dataclass
from decimal import Decimal

RESOURCE_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', 'resources', 'pint_ae'))

SB_RESOURCE_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', 'resources', 'pint_ae_sb'))

ACTIVE_PROFILE_KEY = 'pint-ae-1.0.5'
# PINT AE Self-Billing: the BUYER issues the document on behalf of the supplier (Guidelines V2.1 §10.3). Same data
# model as Billing, its own CustomizationID / ProfileID, type codes and official rule set (resources/pint_ae_sb/).
SELF_BILLING_PROFILE_KEY = 'pint-ae-sb-1.0.5'


@dataclass(frozen=True)
class SpecProfile:
    key: str
    pint_version: str
    release_date: str
    status: str
    source_url: str
    source_zip_sha256: str
    customization_id: str
    profile_id: str
    participant_scheme: str
    # document type codes (UNCL1001 subsets, shipped code lists)
    invoice_type_tax: str
    invoice_type_out_of_scope: str
    credit_type_tax: str
    credit_type_out_of_scope: str
    # official tax categories (Latin letters; see lib/upstream.py for the Greek-Nu defect in the shipped list file)
    tax_categories: tuple
    standard_rate: Decimal  # ibr-190-ae: a Standard-rated 'S' rate MUST be exactly this
    tax_slack: Decimal  # u:slack(...) in aligned-ibrp-s-08 / s-09 / ibr-102-ae
    max_exchange_rate_decimals: int  # ibr-002-ae
    amount_decimals: int
    emirate_codes: tuple  # ibr-128-ae
    predefined_endpoints: tuple  # (reason, endpoint id) - report-only, never exchanged via C3
    self_billing: bool = False
    resource_root: str = RESOURCE_ROOT
    # the container variable naming the validator worker that holds THIS profile's official rule set
    validator_url_env: str = 'NC_EINVOICE_VALIDATOR_URL'
    # --- what a release changed in the rules the engine mirrors (the defaults are the 1.0.4 behaviour, so the profile
    # of an already issued document keeps describing the rules it was really built and validated against)
    period_frequency_tag: str = 'cbc:Description'  # where IBT-008 is written (ibr-005-ae / ibr-160-ae test the Code)
    line_slack: Decimal = Decimal(0)  # ibr-147-ae
    adjustment_slack: Decimal = Decimal(0)  # ibr-131-ae / ibr-146-ae
    sac_required: bool = True  # ibr-185-ae (withdrawn in 1.0.5) and the SAC half of ibr-186-ae
    predefined_buyer_legal_relaxed: bool = False  # ibr-101/180/183-ae exempt 9900000098 and 9900000099
    delivery_emirate_checked: bool = False  # ibr-128-ae reaches the deliver-to address
    principal_is_trn: bool = False  # ibr-132-ae covers the Principal ID (BTAE-14)

    @property
    def resource_dir(self):
        return os.path.join(self.resource_root, self.pint_version)

    @property
    def schematron_dir(self):
        return os.path.join(self.resource_dir, 'schematron')

    @property
    def codelist_dir(self):
        return os.path.join(self.resource_dir, 'codelist')

    @property
    def examples_dir(self):
        return os.path.join(self.resource_dir, 'examples')

    def predefined_endpoint(self, reason):
        return dict(self.predefined_endpoints)[reason]


PROFILES = {
    'pint-ae-1.0.4': SpecProfile(
        key='pint-ae-1.0.4',
        pint_version='1.0.4',
        release_date='2026-06-02',
        status='Final',
        source_url='https://docs.peppol.eu/poac/ae/upcoming/pint-ae/resources.zip',
        source_zip_sha256='1e8b0bd595c672ac9d6fc886ddd0eb8027cb39a1d26bebdcb1ada37b7eee491f',
        customization_id='urn:peppol:pint:billing-1@ae-1',
        profile_id='urn:peppol:bis:billing',
        participant_scheme='0235',
        invoice_type_tax='380',
        invoice_type_out_of_scope='480',
        credit_type_tax='381',
        credit_type_out_of_scope='81',
        tax_categories=('S', 'E', 'O', 'AE', 'Z', 'N'),
        standard_rate=Decimal('5.00'),
        tax_slack=Decimal('0.02'),
        max_exchange_rate_decimals=6,
        amount_decimals=2,
        emirate_codes=('AUH', 'DXB', 'SHJ', 'UAQ', 'FUJ', 'AJM', 'RAK'),
        predefined_endpoints=(
            ('not_onboarded', '9900000098'),  # buyer not subject to / not onboarded on UAE e-invoicing
            ('deemed_supply', '9900000097'),  # deemed supply (transaction type X1XXXXXX)
            ('export', '9900000099'),  # export, receiver not registered in Peppol (XXXXXXX1)
        ),
    ),
    'pint-ae-sb-1.0.4': SpecProfile(
        key='pint-ae-sb-1.0.4',
        pint_version='1.0.4',
        release_date='2026-07-29',
        status='Final',
        source_url='https://docs.peppol.eu/poac/ae/upcoming/pint-ae-sb/resources.zip',
        source_zip_sha256='7e6e58f120132dd2d2a6acf21b4a9318f0d07f2685c30ff282fae0e2a6613d15',
        customization_id='urn:peppol:pint:selfbilling-1@ae-1',
        profile_id='urn:peppol:bis:selfbilling',
        participant_scheme='0235',
        invoice_type_tax='389',
        # 480 / 81 are in the Self-Billing code lists, but Guidelines V2.1 §10.3 allows self-billing only for VAT
        # purposes ("there is no option for self-billing of Commercial Invoices"): the engine never emits them.
        invoice_type_out_of_scope='480',
        credit_type_tax='261',
        credit_type_out_of_scope='81',
        tax_categories=('S', 'E', 'O', 'AE', 'Z', 'N'),
        standard_rate=Decimal('5.00'),
        tax_slack=Decimal('0.02'),
        max_exchange_rate_decimals=6,
        amount_decimals=2,
        emirate_codes=('AUH', 'DXB', 'SHJ', 'UAQ', 'FUJ', 'AJM', 'RAK'),
        predefined_endpoints=(
            ('not_onboarded', '9900000098'),
            ('deemed_supply', '9900000097'),
            ('export', '9900000099'),
        ),
        self_billing=True,
        resource_root=SB_RESOURCE_ROOT,
        validator_url_env='NC_EINVOICE_VALIDATOR_SB_URL',
    ),
    'pint-ae-1.0.5': SpecProfile(
        key='pint-ae-1.0.5',
        pint_version='1.0.5',
        release_date='2026-11-17',
        status='Final',
        source_url='https://docs.peppol.eu/poac/ae/v1.0.5/pint-ae/resources.zip',
        source_zip_sha256='93197ec3f64e644a71ca0753e830a99f859054797d149556970e1e1c1741fbb9',
        customization_id='urn:peppol:pint:billing-1@ae-1',
        profile_id='urn:peppol:bis:billing',
        participant_scheme='0235',
        invoice_type_tax='380',
        invoice_type_out_of_scope='480',
        credit_type_tax='381',
        credit_type_out_of_scope='81',
        tax_categories=('S', 'E', 'O', 'AE', 'Z', 'N'),
        standard_rate=Decimal('5.00'),
        tax_slack=Decimal('0.02'),
        max_exchange_rate_decimals=6,
        amount_decimals=2,
        emirate_codes=('AUH', 'DXB', 'SHJ', 'UAQ', 'FUJ', 'AJM', 'RAK'),
        predefined_endpoints=(
            ('not_onboarded', '9900000098'),  # buyer not subject to / not onboarded on UAE e-invoicing
            ('deemed_supply', '9900000097'),  # deemed supply (transaction type X1XXXXXX)
            ('export', '9900000099'),  # export, receiver not registered in Peppol (XXXXXXX1)
        ),
        period_frequency_tag='cbc:DescriptionCode',
        line_slack=Decimal('0.02'),
        adjustment_slack=Decimal('0.02'),
        sac_required=False,
        predefined_buyer_legal_relaxed=True,
        delivery_emirate_checked=True,
        principal_is_trn=True,
    ),
    'pint-ae-sb-1.0.5': SpecProfile(
        key='pint-ae-sb-1.0.5',
        pint_version='1.0.5',
        release_date='2026-11-17',
        status='Final',
        source_url='https://docs.peppol.eu/poac/ae/v1.0.5/pint-ae-sb/resources.zip',
        source_zip_sha256='27041c5076da1b436a77b1171afc065c1f3cfbbe588869018c3f7f259db5c2a9',
        customization_id='urn:peppol:pint:selfbilling-1@ae-1',
        profile_id='urn:peppol:bis:selfbilling',
        participant_scheme='0235',
        invoice_type_tax='389',
        # 480 / 81 are in the Self-Billing code lists, but Guidelines V2.1 §10.3 allows self-billing only for VAT
        # purposes ("there is no option for self-billing of Commercial Invoices"): the engine never emits them.
        invoice_type_out_of_scope='480',
        credit_type_tax='261',
        credit_type_out_of_scope='81',
        tax_categories=('S', 'E', 'O', 'AE', 'Z', 'N'),
        standard_rate=Decimal('5.00'),
        tax_slack=Decimal('0.02'),
        max_exchange_rate_decimals=6,
        amount_decimals=2,
        emirate_codes=('AUH', 'DXB', 'SHJ', 'UAQ', 'FUJ', 'AJM', 'RAK'),
        predefined_endpoints=(
            ('not_onboarded', '9900000098'),
            ('deemed_supply', '9900000097'),
            ('export', '9900000099'),
        ),
        self_billing=True,
        resource_root=SB_RESOURCE_ROOT,
        validator_url_env='NC_EINVOICE_VALIDATOR_SB_URL',
        period_frequency_tag='cbc:DescriptionCode',
        line_slack=Decimal('0.02'),
        adjustment_slack=Decimal('0.02'),
        sac_required=False,
        predefined_buyer_legal_relaxed=True,
        delivery_emirate_checked=True,
        principal_is_trn=True,
    ),
}


# The companion Peppol specifications of the same UAE release family. Recorded here (the only place release strings may
# live) so documentation cites exact versions.
#   * Self-billing is BUILT since 2026-10-29 (the 'pint-ae-sb-*' profiles above); this entry stays as its citation.
#   * The UAE Tax Data Document is reported to the tax authority by the issuer's and the receiver's side; under the
#     five-corner model that is the ASPs (Guidelines V2.1 §5.1 steps 4 and 7), never this engine (Corner 1).
COMPANION_SPECS = {
    'pint-ae-sb': {
        'title': 'PINT AE Self-Billing',
        'version': '1.0.5',
        'url': 'https://docs.peppol.eu/poac/ae/v1.0.5/pint-ae-sb/',
        'invoice_type_codes': ('389', '480'),
        'credit_type_codes': ('261', '81'),
    },
    'ae-tdd': {
        'title': 'UAE Tax Data Document',
        'version': '1.0.4',
        'release_date': '2026-07-29',
        'status': 'Final',
        'url': 'https://docs.peppol.eu/poac/ae/upcoming/ae-tdd/release-notes/',
    },
}


def get_profile(key=None):
    """The profile for ``key`` (default: the active one). Unknown key ⇒ KeyError, never a silent fallback."""
    return PROFILES[key or ACTIVE_PROFILE_KEY]


def _parse_manifest(manifest_path):
    entries = {}
    with open(manifest_path, encoding='utf-8') as handle:
        for line in handle:
            line = line.rstrip('\n')
            if not line or line.startswith('#'):
                continue
            digest, _sep, relpath = line.partition('  ')
            entries[relpath] = digest
    return entries


def _sha256(path):
    with open(path, 'rb') as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def verify_resources(profile=None, root=None):
    """Problems found between the vendored official files and their manifest, as a list of strings (empty = intact).

    Detects a changed file, a missing file and an UNLISTED extra file, so neither an edit nor an addition to the
    official resources can go unnoticed. ``root`` lets a test point at a tampered copy."""
    profile = profile or get_profile()
    root = root or profile.resource_dir
    manifest = os.path.join(root, 'MANIFEST.txt')
    if not os.path.isfile(manifest):
        return ['MANIFEST.txt is missing']
    problems = []
    entries = _parse_manifest(manifest)
    for relpath, digest in sorted(entries.items()):
        path = os.path.join(root, *relpath.split('/'))
        if not os.path.isfile(path):
            problems.append('missing: %s' % relpath)
        elif _sha256(path) != digest:
            problems.append('changed: %s' % relpath)
    on_disk = set()
    for folder, _dirs, files in os.walk(root):
        for name in files:
            rel = os.path.relpath(os.path.join(folder, name), root).replace(os.sep, '/')
            if rel != 'MANIFEST.txt':
                on_disk.add(rel)
    for rel in sorted(on_disk - set(entries)):
        problems.append('unlisted: %s' % rel)
    return problems


def manifest_sha256(profile=None):
    """sha256 of the vendored MANIFEST.txt: the fingerprint of the exact official files this engine is pinned to.

    The validator worker must report the same value for the rules it ran, so a worker holding a different release (or
    an
    edited rule) can never be taken for the pinned one."""
    profile = profile or get_profile()
    return _sha256(os.path.join(profile.resource_dir, 'MANIFEST.txt'))
