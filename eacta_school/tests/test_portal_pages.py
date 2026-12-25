from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.tests.common import HttpCase, tagged
from odoo.tools import file_open

SUBPAGES = ['', '/timetable', '/attendance', '/grades', '/fees', '/homework', '/life']


@tagged('post_install', '-at_install')
class TestPortalPages(HttpCase):
    """Les pages du portail s'affichent réellement (gabarits QWeb compris)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.year = env['eacta.academic.year'].search([('state', '=', 'open')], limit=1) \
            or env['eacta.academic.year'].search([], limit=1)
        cls.term = cls.year.term_ids[:1] or env['eacta.term'].create({
            'name': 'Trimestre portail',
            'academic_year_id': cls.year.id,
            'date_start': cls.year.date_start,
            'date_end': cls.year.date_start + timedelta(days=90),
        })
        cls.klass = env['eacta.class'].create({
            'name': 'Classe portail',
            'academic_year_id': cls.year.id,
            'level_id': env['eacta.school.level'].search([], limit=1).id,
            'capacity': 10,
        })
        cls.course = env['eacta.course'].create({
            'name': 'Cours portail',
            'code': 'PORTAL-T',
            'class_ids': [(4, cls.klass.id)],
        })
        cls.parent = env['res.partner'].create({
            'name': 'Parent portail',
            'email': 'parent.portail@example.com',
            'is_school_parent': True,
        })
        env['res.users'].create({
            'name': 'Parent portail',
            'login': 'parent_portail',
            'password': 'parent_portail',
            'partner_id': cls.parent.id,
            'groups_id': [(6, 0, [env.ref('base.group_portal').id])],
        })
        cls.student = env['eacta.student'].create({
            'name': 'Élève portail',
            'current_class_id': cls.klass.id,
            'class_ids': [(4, cls.klass.id)],
            'parent_ids': [(4, cls.parent.id)],
            'state': 'enrolled',
        })
        cls.result = env['eacta.student.result'].create({
            'student_id': cls.student.id,
            'academic_year_id': cls.year.id,
            'class_id': cls.klass.id,
            'term_id': cls.term.id,
            'average': 15.0,
            'rank': 1,
            'class_size': 10,
        })
        cls.exam = env['eacta.exam'].create({
            'name': 'Contrôle portail',
            'course_id': cls.course.id,
            'date': fields.Date.today(),
            'exam_type': 'quiz',
            'state': 'grading',
        })
        cls.grade = env['eacta.course.grade'].create({
            'exam_id': cls.exam.id,
            'student_id': cls.student.id,
            'class_id': cls.klass.id,
            'grade': 15.0,
            'status': 'graded',
            'state': 'published',
        })

    def _open(self, path):
        response = self.url_open(path)
        self.assertEqual(response.status_code, 200, path)
        return response.text

    def test_01_parent_opens_every_student_page(self):
        self.authenticate('parent_portail', 'parent_portail')
        self._open('/my/school')
        for subpage in SUBPAGES:
            with self.subTest(page=subpage or 'student'):
                self._open(f'/my/school/student/{self.student.id}{subpage}')

    def test_02_grades_page_shows_report_card_mention(self):
        self.authenticate('parent_portail', 'parent_portail')
        url = f'/my/school/student/{self.student.id}/grades'
        for average, mention in [(17.0, 'Félicitations'), (15.0, 'Compliments'), (13.0, 'Encouragements'),
                                 (9.0, 'Avertissement de travail')]:
            with self.subTest(average=average):
                self.result.average = average
                self.env.flush_all()
                page = self._open(url)
                self.assertIn(mention, page)
                self.assertIn('Contrôle portail', page)

    def test_03_draft_grade_stays_hidden(self):
        self.grade.state = 'draft'
        self.authenticate('parent_portail', 'parent_portail')
        self.assertNotIn('Contrôle portail', self._open(f'/my/school/student/{self.student.id}/grades'))

    def test_04_other_child_is_refused(self):
        other = self.env['eacta.student'].create({'name': 'Autre élève', 'state': 'enrolled'})
        self.authenticate('parent_portail', 'parent_portail')
        for subpage in SUBPAGES:
            with self.subTest(page=subpage or 'student'):
                response = self.url_open(f'/my/school/student/{other.id}{subpage}')
                self.assertIn(response.status_code, (403, 404))

    def test_05_demo_accounts_have_no_password_in_data(self):
        with file_open('eacta_school/data/school_demo_courses_students.xml', 'rb') as data:
            tree = etree.parse(data)
        self.assertFalse(tree.xpath("//record[@model='res.users']/field[@name='password']"))
