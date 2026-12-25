from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestFeeAccounting(TransactionCase):
    """Un paiement enregistré à l'école arrive dans la comptabilité Odoo et solde la facture."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        journals = cls.env['account.journal'].search([('company_id', '=', cls.env.company.id)])
        if not {'sale', 'cash', 'bank'} <= set(journals.mapped('type')):
            cls.skipTest(cls, "Aucun plan comptable installé")
        cls.parent = cls.env['res.partner'].create({'name': 'Parent compta', 'email': 'parent.compta@example.com'})
        cls.student = cls.env['eacta.student'].create({
            'name': 'Élève compta', 'state': 'enrolled', 'parent_ids': [(4, cls.parent.id)],
        })
        cls.accountant = cls.env['res.users'].create({
            'name': 'Comptable école',
            'login': 'comptable_ecole_test',
            'email': 'comptable.ecole@example.com',
            'groups_id': [(6, 0, [cls.env.ref('eacta_school.group_eacta_school_finance').id])],
        })

    def _fee(self, amount=300.0, env=None):
        return (env or self.env)['eacta.student.fee'].create({
            'student_id': self.student.id,
            'fee_type_id': self.env.ref('eacta_school.fee_type_activities').id,
            'amount': amount,
            'parent_id': self.parent.id,
        })

    def _pay(self, fee, amount, **vals):
        return fee.env['eacta.fee.payment'].create({'fee_id': fee.id, 'amount': amount, 'method': 'cash', **vals})

    def _invoice(self, fee):
        return fee.sudo().move_id

    def test_01_partial_then_full_payment(self):
        fee = self._fee()
        payment = self._pay(fee, 100.0, date=date(2026, 10, 5))
        accounting = payment.account_payment_id
        self.assertTrue(accounting)
        self.assertIn(accounting.state, ('in_process', 'paid'))
        self.assertEqual(accounting.move_id.state, 'posted')
        self.assertEqual((accounting.payment_type, accounting.amount, accounting.date),
                         ('inbound', 100.0, date(2026, 10, 5)))
        self.assertEqual(accounting.partner_id, self.parent)
        self.assertEqual(accounting.currency_id, fee.currency_id)
        self.assertEqual(accounting.memo, f"{payment.name} - {fee.name}")
        self.assertEqual(self._invoice(fee).payment_state, 'partial')
        self.assertAlmostEqual(self._invoice(fee).amount_residual, 200.0, places=2)

        self._pay(fee, 200.0)
        self.assertEqual(fee.state, 'paid')
        self.assertIn(self._invoice(fee).payment_state, ('paid', 'in_payment'))
        self.assertAlmostEqual(self._invoice(fee).amount_residual, 0.0, places=2)

    def test_02_refund_reopens_the_invoice(self):
        fee = self._fee()
        payment = self._pay(fee, 300.0)
        refund = self._pay(fee, 50.0, payment_type='refund', refund_payment_id=payment.id)
        self.assertEqual(refund.account_payment_id.payment_type, 'outbound')
        self.assertAlmostEqual(self._invoice(fee).amount_residual, 50.0, places=2)
        self.assertAlmostEqual(fee.amount_due, 50.0, places=2)
        self._pay(fee, 50.0)
        self.assertAlmostEqual(self._invoice(fee).amount_residual, 0.0, places=2)

    def test_03_journal_follows_payment_method(self):
        fee = self._fee()
        self.assertEqual(self._pay(fee, 100.0, method='cash').account_payment_id.journal_id.type, 'cash')
        self.assertEqual(self._pay(fee, 100.0, method='check').account_payment_id.journal_id.type, 'bank')

    def test_04_school_accountant_without_odoo_accounting_rights(self):
        fee = self._fee(env=self.env(user=self.accountant))
        payment = self._pay(fee, 300.0)
        self.assertTrue(payment.sudo().account_payment_id)
        self.assertAlmostEqual(self._invoice(fee).amount_residual, 0.0, places=2)
        spec = {'name': {}, 'account_payment_id': {'fields': {'display_name': {}}}}
        self.assertTrue(payment.web_read(spec)[0]['account_payment_id'])

    def test_05_failure_keeps_payment_and_can_be_retried(self):
        fee = self._fee()
        Payment = type(self.env['account.payment'])
        with patch.object(Payment, 'action_post', side_effect=UserError("Panne simulée")), \
                self.assertLogs('odoo.addons.eacta_school.models.eacta_fee', 'WARNING'):
            payment = self._pay(fee, 300.0)
        self.assertEqual(fee.state, 'paid')
        self.assertFalse(payment.account_payment_id)
        self.assertFalse(self.env['account.payment'].search([('memo', 'like', payment.name)]))
        self.assertIn('Panne simulée', ' '.join(fee.message_ids.mapped('body')))

        payment.action_sync_accounting()
        accounting = payment.account_payment_id
        self.assertTrue(accounting)
        self.assertAlmostEqual(self._invoice(fee).amount_residual, 0.0, places=2)
        payment.action_sync_accounting()
        self.assertEqual(payment.account_payment_id, accounting)
        self.assertEqual(self.env['account.payment'].search_count([('memo', 'like', payment.name)]), 1)

    def test_06_accounted_payment_is_locked(self):
        payment = self._pay(self._fee(), 100.0)
        with self.assertRaises(UserError):
            payment.write({'date': date(2026, 9, 1)})
        with self.assertRaises(UserError):
            payment.unlink()
        payment.write({'note': 'Remarque modifiable'})
