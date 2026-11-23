from datetime import timedelta

from odoo import models


class AccountantWorkExport(models.Model):
    _inherit = 'smb.accountant.export'

    def _work_entries(self, company, start, end):
        wizard = self.env['hr.export.work.entries'].sudo().with_company(company).with_context(
            allowed_company_ids=[company.id], active_ids=None)
        files = {}
        while start <= end:
            year, month = start.year, start.month
            _, last = wizard._get_default_period_dates({'reference_year': year, 'reference_month': str(month)})
            stop = min(last, end)
            export = wizard.new({'company_id': company.id, 'reference_year': year, 'reference_month': str(month),
                                 'period_start': start, 'period_stop': stop})
            export.eligible_employee_line_ids = export._get_eligible_employee_lines(period_start=start, period_stop=stop)
            files[f'{year:04d}-{month:02d}.txt'] = export._generate_export_file(company.id)
            start = stop + timedelta(days=1)
        return files
