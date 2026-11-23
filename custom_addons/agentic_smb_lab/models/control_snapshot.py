from odoo import fields, models


class SmbDeploymentSnapshot(models.Model):
    _name = 'smb.agent.deployment.snapshot'
    _inherit = 'smb.control.record'
    _description = 'Immutable I2 synthetic deployment snapshot'

    deployment_id = fields.Many2one('smb.agent.deployment', required=True, readonly=True, ondelete='restrict', check_company=True)
    agent_version_id = fields.Many2one('smb.agent.version', required=True, readonly=True, ondelete='restrict', check_company=True)
    activation_revision = fields.Integer(required=True, readonly=True)
    normalized_settings = fields.Json(required=True, readonly=True)
    snapshot_hash = fields.Char(required=True, readonly=True)
    candidate_bundle_hash = fields.Char(required=True, readonly=True)
    activated_at = fields.Datetime(required=True, readonly=True)

    _activation_unique = models.Constraint('UNIQUE(deployment_id, activation_revision)', 'The activation is already recorded.')

    def _set(self, values):
        raise ValueError('Deployment snapshots are immutable.')
