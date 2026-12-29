# -*- coding: utf-8 -*-
"""Hours and days a payslip pays differently: overtime split by day / night / rest day, sick days by legal tiers.

Overtime: Odoo stores, per attendance, how MANY approved extra hours it has, not when they were worked. They are taken
as the LAST hours before check-out. An attendance that starts on a rest day (not a working day of the contract's
schedule, or a public holiday) is rest-day overtime as a whole.
Sick leave: CALENDAR days (the daily wage is the month divided by 30), cumulated from 1 January."""
from datetime import datetime, time, timedelta

import pytz

from odoo import models

# company source of the multipliers -> 'law' reads <COUNTRY>_OT_<KIND>, <COUNTRY>_OT_NIGHT_FROM / _TO
OVERTIME_PARAM = {'day': 'OT_DAY', 'night': 'OT_NIGHT', 'rest': 'OT_REST'}


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    def _nc_law_country(self):
        return (self.company_id.country_id.code or '').upper()

    def _nc_night_window(self):
        company = self.company_id
        if company.nc_overtime_source == 'law':
            get, country = self.env['ncollection.payroll.parameter']._nc_get, self._nc_law_country()
            return (get(country, country + '_OT_NIGHT_FROM', self.date_to).value,
                    get(country, country + '_OT_NIGHT_TO', self.date_to).value)
        return company.nc_night_from, company.nc_night_to

    @staticmethod
    def _nc_night_hours(start, stop, night_from, night_to):
        """Hours of [start, stop] (local, naive) inside the daily night window, which may cross midnight."""
        if night_from == night_to:
            return 0.0
        total, day = 0.0, start.date() - timedelta(days=1)
        while day <= stop.date():
            midnight = datetime.combine(day, time.min)
            begin = midnight + timedelta(hours=night_from)
            end = midnight + timedelta(hours=night_to + (24 if night_to < night_from else 0))
            total += max((min(stop, end) - max(start, begin)).total_seconds(), 0.0) / 3600.0
            day += timedelta(days=1)
        return total

    def _nc_is_rest_day(self, day):
        calendar = self.contract_id.resource_calendar_id
        if not calendar:
            return False
        # Odoo's own answer for the calendar's greyed days: not a working day, or a public holiday of the company
        start = pytz.timezone(calendar.tz or 'UTC').localize(datetime.combine(day, time.min))
        unusual = calendar._get_unusual_days(start, start + timedelta(hours=23, minutes=59), self.company_id)
        return bool(unusual.get(str(day)))

    def _nc_overtime_split(self, attendances):
        """{'day', 'night', 'rest'} hours; their sum is exactly the validated overtime of the attendances."""
        result = {'day': 0.0, 'night': 0.0, 'rest': 0.0}
        worked = attendances.filtered('validated_overtime_hours')
        if not worked:
            return result
        night_from, night_to = self._nc_night_window()
        tz = pytz.timezone(self.employee_id.tz or self.company_id.resource_calendar_id.tz or 'UTC')

        def local(moment):
            return pytz.UTC.localize(moment).astimezone(tz).replace(tzinfo=None)
        for att in worked:
            hours = att.validated_overtime_hours
            if hours < 0 or not att.check_out:          # missing hours (absence management) stay with the day rate
                result['day'] += hours
                continue
            if self._nc_is_rest_day(local(att.check_in).date()):
                result['rest'] += hours
                continue
            stop = local(att.check_out)
            night = min(self._nc_night_hours(stop - timedelta(hours=hours), stop, night_from, night_to), hours)
            result['night'] += night
            result['day'] += hours - night
        return result

    # ------------------------------------------------------------------ sick leave
    def _nc_sick_days(self):
        """[(day, fraction)] of the employee's validated tiered sick leave, 1 January .. end of the period."""
        year_start = self.date_from.replace(month=1, day=1)
        days = {}
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', '=', self.employee_id.id), ('state', '=', 'validate'),
                ('holiday_status_id.nc_sick_leave', '=', True), ('holiday_status_id.unpaid', '=', False),
                ('request_date_from', '<=', self.date_to), ('request_date_to', '>=', year_start)]):
            single = leave.request_date_from == leave.request_date_to
            part = min(leave.number_of_days, 1.0) if single and leave.number_of_days else 1.0
            day = max(leave.request_date_from, year_start)
            while day <= min(leave.request_date_to, self.date_to):
                days[day] = min(days.get(day, 0.0) + part, 1.0)
                day += timedelta(days=1)
        return sorted(days.items())

    def _nc_sick_days_in_period(self):
        return round(sum(part for day, part in self._nc_sick_days() if day >= self.date_from), 2)

    def _nc_sick_unpaid_days(self, param):
        """Days of pay lost to sick leave in the period: each day at (1 - rate of its tier). ``param`` records the
        parameters used, so an unverified tier blocks the approval as any other legal figure does."""
        if not self._nc_sick_days_in_period():
            return 0.0                                  # nothing to pay differently: no legal figure is used
        country = self._nc_law_country()
        Param = self.env['ncollection.payroll.parameter'].sudo()
        if not Param.search_count([('country_code', '=', country), ('code', '=', country + '_SICK_TIERS'),
                                   ('date_from', '<=', self.date_to)], limit=1):
            return 0.0
        tiers = [(param('%s_SICK_T%d_DAYS' % (country, i)), param('%s_SICK_T%d_RATE' % (country, i)))
                 for i in range(1, int(param(country + '_SICK_TIERS')) + 1)]
        lost, cumulated, year = 0.0, 0.0, None
        for day, part in self._nc_sick_days():
            if day.year != year:
                cumulated, year = 0.0, day.year
            if day >= self.date_from:
                limit, rate = 0.0, 0.0                  # beyond the last tier: no pay
                for tier_days, tier_rate in tiers:
                    limit += tier_days
                    if cumulated < limit:
                        rate = tier_rate
                        break
                lost += part * (1.0 - rate)
            cumulated += part
        return round(lost, 4)
