import json
from inspect import unwrap
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from core.api.portal_views import portal_payment_packages
from .models import PackageRevision
from .pricing import DEFAULTS, packages, visit_terms


class PackageSettingsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('package-editor')
        self.body = dict(key='silver', version='base-1', active=True,
                         terms=dict(DEFAULTS['silver'], supplier=51000))

    def request(self, body=None, role='IT', branch=''):
        factory = RequestFactory()
        request = factory.get('/') if body is None else factory.post('/', json.dumps(body), content_type='application/json')
        request.portal_user = self.user
        request.portal_access = {'roles': [role], 'grants': [
            SimpleNamespace(role=role, branch=branch, product='', pk=1, group_configuration_id=None)]}
        return unwrap(portal_payment_packages)(request)

    def test_scope_and_validation(self):
        for payload in [None, self.body]:
            self.assertEqual(self.request(payload, role='JBL_OFFICER').status_code, 403)
            self.assertEqual(self.request(payload, branch='Training').status_code, 403)
        for invalid in [dict(insurance=101), dict(supplier=0), dict(instalments={'25': 200})]:
            body = dict(self.body, terms={**self.body['terms'], **invalid})
            self.assertEqual(self.request(body).status_code, 400)
        self.assertFalse(PackageRevision.objects.exists())

    def test_snapshot_replay_stale_write_and_retirement(self):
        visit = dict(payment_package='silver', package_version='base-1', monthly_instalment='4900')
        old = visit_terms(visit, 12, {})
        for _ in range(2):
            response = self.request(self.body)
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(PackageRevision.objects.count(), 1)
        self.assertEqual(self.request(dict(self.body, active=False)).status_code, 400)
        self.assertEqual(visit_terms(visit, 12, old)['package']['supplier'], 49999)
        with self.assertRaises(ValueError):
            visit_terms(visit, 12, {})
        visit['package_version'] = packages()['silver']['version']
        self.assertEqual(visit_terms(visit, 12, {})['package']['supplier'], 51000)
        response = self.request(dict(self.body, active=False, version=visit['package_version']))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('silver', packages())
        self.assertFalse(json.loads(self.request().content)['packages']['silver']['active'])

