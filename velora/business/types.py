"""The kinds of business an owner can pick at sign-up ("What do you do?").

``business_type`` is the specific trade (tattoo, nails, car wash ...). Each one
belongs to one of the broader ``business_category`` groups the rest of Velora
already understands (bot browsing, booking page art, search data), so picking a
type also sets the category. Every type gets the same dashboard features; only
the starter presets the frontend offers change (src/lib/businessTypes.ts).

"other" lets an owner type what they do in ``business_type_other``.

Keep the ids in step with the frontend list.
"""

# id: (label, category code, word for the people who book)
BUSINESS_TYPES = {
    'barber': ('Barbershop', 'BSC', 'client'),
    'salon': ('Hair salon', 'SC', 'client'),
    'braids': ('Braids & locs', 'SPC', 'client'),
    'nails': ('Nails', 'SPC', 'client'),
    'makeup': ('Makeup artist', 'SPC', 'client'),
    'lashes': ('Lashes & brows', 'SPC', 'client'),
    'spa': ('Spa', 'SP', 'guest'),
    'massage': ('Massage', 'SP', 'client'),
    'skin': ('Skin & beauty clinic', 'BCC', 'client'),
    'tattoo': ('Tattoo & piercing', 'SPC', 'client'),
    'fitness': ('Fitness & personal training', 'OTH', 'client'),
    'photography': ('Photography', 'OTH', 'client'),
    'tutoring': ('Tutoring & lessons', 'OTH', 'student'),
    'carwash': ('Car wash & detailing', 'OTH', 'customer'),
    'clinic': ('Health clinic', 'OTH', 'patient'),
    'other': ('Other', 'OTH', 'client'),
}

OTHER = 'other'
TYPE_CHOICES = [(key, value[0]) for key, value in BUSINESS_TYPES.items()]


def category_for(business_type):
    entry = BUSINESS_TYPES.get(business_type)
    return entry[1] if entry else None


def type_label(business):
    """What the business does, in words: the owner's own words for "Other"."""
    if business.business_type == OTHER and business.business_type_other:
        return business.business_type_other
    entry = BUSINESS_TYPES.get(business.business_type)
    if entry:
        return entry[0]
    return business.get_business_category_display().replace(' Category', '')
