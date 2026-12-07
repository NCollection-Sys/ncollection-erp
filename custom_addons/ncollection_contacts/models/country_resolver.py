# -*- coding: utf-8 -*-
"""Country values typed by a person (an import cell, a search) -> ONE ``res.country`` record, in any
interface language.

Recognised, case- and spacing-insensitive: the country's name in EVERY installed language (English and Arabic alike,
whatever the user's own language is), ISO 3166 alpha-2 (``EG``) and alpha-3 (``EGY``) codes, and a short list of
unambiguous common aliases (``UAE``, ``KSA``, ``USA``, ``UK``...). Nothing is guessed: a value that matches no country
returns no record, a value that matches more than one returns all of them, and the caller refuses both with the
original value. Never stores a free string in the relational field.
"""
import re
import unicodedata

# ISO 3166-1 alpha-3 -> alpha-2 (res.country stores alpha-2 in ``code``; Odoo has no alpha-3 column)
_ISO3 = (
    'ABW:AW AFG:AF AGO:AO AIA:AI ALA:AX ALB:AL AND:AD ARE:AE ARG:AR ARM:AM ASM:AS ATA:AQ ATF:TF ATG:AG AUS:AU AUT:AT '
    'AZE:AZ BDI:BI BEL:BE BEN:BJ BES:BQ BFA:BF BGD:BD BGR:BG BHR:BH BHS:BS BIH:BA BLM:BL BLR:BY BLZ:BZ BMU:BM BOL:BO '
    'BRA:BR BRB:BB BRN:BN BTN:BT BVT:BV BWA:BW CAF:CF CAN:CA CCK:CC CHE:CH CHL:CL CHN:CN CIV:CI CMR:CM COD:CD COG:CG '
    'COK:CK COL:CO COM:KM CPV:CV CRI:CR CUB:CU CUW:CW CXR:CX CYM:KY CYP:CY CZE:CZ DEU:DE DJI:DJ DMA:DM DNK:DK DOM:DO '
    'DZA:DZ ECU:EC EGY:EG ERI:ER ESH:EH ESP:ES EST:EE ETH:ET FIN:FI FJI:FJ FLK:FK FRA:FR FRO:FO FSM:FM GAB:GA GBR:GB '
    'GEO:GE GGY:GG GHA:GH GIB:GI GIN:GN GLP:GP GMB:GM GNB:GW GNQ:GQ GRC:GR GRD:GD GRL:GL GTM:GT GUF:GF GUM:GU GUY:GY '
    'HKG:HK HMD:HM HND:HN HRV:HR HTI:HT HUN:HU IDN:ID IMN:IM IND:IN IOT:IO IRL:IE IRN:IR IRQ:IQ ISL:IS ISR:IL ITA:IT '
    'JAM:JM JEY:JE JOR:JO JPN:JP KAZ:KZ KEN:KE KGZ:KG KHM:KH KIR:KI KNA:KN KOR:KR KWT:KW LAO:LA LBN:LB LBR:LR LBY:LY '
    'LCA:LC LIE:LI LKA:LK LSO:LS LTU:LT LUX:LU LVA:LV MAC:MO MAF:MF MAR:MA MCO:MC MDA:MD MDG:MG MDV:MV MEX:MX MHL:MH '
    'MKD:MK MLI:ML MLT:MT MMR:MM MNE:ME MNG:MN MNP:MP MOZ:MZ MRT:MR MSR:MS MTQ:MQ MUS:MU MWI:MW MYS:MY MYT:YT NAM:NA '
    'NCL:NC NER:NE NFK:NF NGA:NG NIC:NI NIU:NU NLD:NL NOR:NO NPL:NP NRU:NR NZL:NZ OMN:OM PAK:PK PAN:PA PCN:PN PER:PE '
    'PHL:PH PLW:PW PNG:PG POL:PL PRI:PR PRK:KP PRT:PT PRY:PY PSE:PS PYF:PF QAT:QA REU:RE ROU:RO RUS:RU RWA:RW SAU:SA '
    'SDN:SD SEN:SN SGP:SG SGS:GS SHN:SH SJM:SJ SLB:SB SLE:SL SLV:SV SMR:SM SOM:SO SPM:PM SRB:RS SSD:SS STP:ST SUR:SR '
    'SVK:SK SVN:SI SWE:SE SWZ:SZ SXM:SX SYC:SC SYR:SY TCA:TC TCD:TD TGO:TG THA:TH TJK:TJ TKL:TK TKM:TM TLS:TL TON:TO '
    'TTO:TT TUN:TN TUR:TR TUV:TV TWN:TW TZA:TZ UGA:UG UKR:UA UMI:UM URY:UY USA:US UZB:UZ VAT:VA VCT:VC VEN:VE VGB:VG '
    'VIR:VI VNM:VN VUT:VU WLF:WF WSM:WS XKX:XK YEM:YE ZAF:ZA ZMB:ZM ZWE:ZW'
)
ISO3 = dict(pair.split(':') for pair in _ISO3.split())

# unambiguous aliases only (each names exactly one country), normalised form -> alpha-2
ALIASES = {
    'uae': 'AE', 'u a e': 'AE', 'emirates': 'AE', 'the emirates': 'AE', 'الامارات': 'AE', 'امارات': 'AE',
    'الامارات العربيه': 'AE', 'دوله الامارات': 'AE', 'دوله الامارات العربيه المتحده': 'AE',
    'ksa': 'SA', 'saudi': 'SA', 'kingdom of saudi arabia': 'SA', 'السعوديه': 'SA', 'المملكه العربيه السعوديه': 'SA',
    'usa': 'US', 'u s a': 'US', 'us': 'US', 'united states of america': 'US', 'america': 'US', 'امريكا': 'US',
    'الولايات المتحده': 'US', 'الولايات المتحده الامريكيه': 'US',
    'uk': 'GB', 'u k': 'GB', 'great britain': 'GB', 'britain': 'GB', 'england': 'GB', 'بريطانيا': 'GB',
    'المملكه المتحده': 'GB',
    'egypt': 'EG', 'arab republic of egypt': 'EG', 'جمهوريه مصر العربيه': 'EG', 'مصر': 'EG',
    'south korea': 'KR', 'korea south': 'KR', 'north korea': 'KP', 'korea north': 'KP',
    'russia': 'RU', 'syria': 'SY', 'سوريا': 'SY', 'سوريه': 'SY', 'iran': 'IR', 'turkey': 'TR', 'turkiye': 'TR',
    'vietnam': 'VN', 'laos': 'LA', 'bolivia': 'BO', 'venezuela': 'VE', 'tanzania': 'TZ', 'moldova': 'MD',
    'palestine': 'PS', 'فلسطين': 'PS', 'czech republic': 'CZ', 'czechia': 'CZ', 'holland': 'NL',
    'the netherlands': 'NL', 'ivory coast': 'CI', 'cape verde': 'CV', 'swaziland': 'SZ', 'burma': 'MM',
    'macedonia': 'MK', 'vatican': 'VA', 'brunei': 'BN', 'taiwan': 'TW',
    'الكويت': 'KW', 'قطر': 'QA', 'البحرين': 'BH', 'عمان': 'OM', 'سلطنه عمان': 'OM', 'الاردن': 'JO', 'لبنان': 'LB',
    'العراق': 'IQ', 'اليمن': 'YE', 'السودان': 'SD', 'ليبيا': 'LY', 'تونس': 'TN', 'الجزائر': 'DZ', 'المغرب': 'MA',
    'الامارات العربيه المتحده': 'AE', 'المملكه العربيه السعوديه ': 'SA', 'جمهوريه مصر': 'EG',
    'الولايات المتحده الامريكيه ': 'US', 'سلطنه عمان ': 'OM', 'المملكه الاردنيه الهاشميه': 'JO',
    'الهند': 'IN', 'باكستان': 'PK', 'الصين': 'CN', 'تركيا': 'TR', 'المانيا': 'DE', 'فرنسا': 'FR',
}

_ARABIC_FOLD = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ٱ': 'ا', 'ة': 'ه', 'ى': 'ي', 'ـ': None})
_PUNCT = re.compile(r"[.,;:()\[\]{}'\"`’‘“”_/\\-]+")


def normalize(value):
    """Comparable form: NFKC, case-folded, Arabic letter variants folded, punctuation -> space, spaces collapsed;
    a leading Arabic article stays (it is part of most Arabic names) but tatweel and diacritics go."""
    if value is None:
        return ''
    text = unicodedata.normalize('NFKC', str(value)).strip().casefold()
    text = ''.join(ch for ch in text if unicodedata.category(ch) != 'Mn')   # Arabic harakat, accents
    text = text.translate(_ARABIC_FOLD)
    text = _PUNCT.sub(' ', text)
    return ' '.join(text.split())


def country_index(env):
    """normalised key -> set of res.country ids, built from every installed language's names, codes and aliases."""
    Country = env['res.country'].sudo().with_context(active_test=False)
    countries = Country.search([])
    index = {}

    def add(key, country_id):
        if key:
            index.setdefault(key, set()).add(country_id)

    by_code = {c.code.upper(): c.id for c in countries if c.code}
    langs = [code for code, _name in env['res.lang'].get_installed()] or ['en_US']
    if 'en_US' not in langs:
        langs.append('en_US')
    for lang in langs:
        for country in countries.with_context(lang=lang):
            add(normalize(country.name), country.id)
    for code, country_id in by_code.items():
        add(normalize(code), country_id)
    for iso3, iso2 in ISO3.items():
        if iso2 in by_code:
            add(normalize(iso3), by_code[iso2])
    for alias, iso2 in ALIASES.items():
        if iso2 in by_code:
            add(normalize(alias), by_code[iso2])
    return index


def resolve_country(env, value, index=None):
    """The ``res.country`` ids that ``value`` names (empty: unknown; more than one: ambiguous)."""
    key = normalize(value)
    if not key:
        return set()
    index = index if index is not None else country_index(env)
    found = index.get(key)
    if found:
        return set(found)
    if key.startswith('ال') and index.get(key[2:]):          # "الكويت" vs "كويت"
        return set(index[key[2:]])
    if index.get('ال' + key):
        return set(index['ال' + key])
    return set()
