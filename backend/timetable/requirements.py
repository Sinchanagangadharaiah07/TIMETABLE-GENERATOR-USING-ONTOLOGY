import math


def is_project_subject(subject):
    """Projects are supervised theory work, even when source sheets mislabel them as labs."""
    name = str(getattr(subject, 'name', '') or '').casefold()
    return 'project' in name


def project_daily_theory_limit(subject):
    """Allow project work to use multiple theory periods per day while spreading hours."""
    if not is_project_subject(subject):
        return 1
    hours = required_theory_hours(subject)
    return max(1, math.ceil(hours / 5))


def _whole_hours(value, field_name):
    try:
        hours = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{field_name} must be a non-negative whole number') from exc
    if not math.isfinite(hours) or hours < 0 or not hours.is_integer():
        raise ValueError(f'{field_name} must be a non-negative whole number')
    return int(hours)


def required_theory_hours(subject):
    explicit_hours = getattr(subject, 'theory_hours', None)
    if is_project_subject(subject):
        if explicit_hours is not None and _whole_hours(explicit_hours, f'{subject.code} theory hours') > 0:
            return _whole_hours(explicit_hours, f'{subject.code} theory hours')
        weekly_hours = getattr(subject, 'hours_per_week', None)
        if weekly_hours is not None and _whole_hours(weekly_hours, f'{subject.code} weekly hours') > 0:
            return _whole_hours(weekly_hours, f'{subject.code} weekly hours')
        return _whole_hours(getattr(subject, 'credits', 0) or 0, f'{subject.code} credits')
    if explicit_hours is not None:
        return _whole_hours(explicit_hours, f'{subject.code} theory hours')

    credits = _whole_hours(getattr(subject, 'credits', 0) or 0, f'{subject.code} credits')
    if getattr(subject, 'requires_lab', False):
        return credits if credits >= 2 else 0
    return credits or _whole_hours(
        getattr(subject, 'hours_per_week', 0) or 0,
        f'{subject.code} weekly hours',
    )


def required_lab_hours(subject):
    if is_project_subject(subject):
        return 0
    lab_hours = getattr(subject, 'lab_hours', None)
    return 0 if lab_hours is None else _whole_hours(lab_hours, f'{subject.code} lab hours')
