"""Private candidate: URL boundaries and existing RPC protections."""
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from odoo.exceptions import AccessError, ValidationError
from odoo.service.model import get_public_method
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'line_candidate', 'line_ci')
class TestCandidateApiBoundaries(TransactionCase):
    def setUp(self):
        super().setUp()
        self.service = self.env['line.api.service']

    def _operations(self, value):
        s = self.service
        return (
            lambda: s._get_profile_raw('candidate-dummy', value),
            lambda: s._get_content_raw('candidate-dummy', value),
            lambda: s.richmenu_upload_image_ex(value, b'x', access_token='candidate-dummy'),
            lambda: s.richmenu_set_default(value, access_token='candidate-dummy'),
            lambda: s.richmenu_link_to_user(value, 'Utest', access_token='candidate-dummy'),
            lambda: s.richmenu_link_to_user('richmenu-test', value, access_token='candidate-dummy'),
            lambda: s.richmenu_unlink_from_user(value, access_token='candidate-dummy'),
            lambda: s.richmenu_get_user_menu(value, access_token='candidate-dummy'),
            lambda: s.richmenu_delete_ex(value, access_token='candidate-dummy'),
            lambda: s.richmenu_update_alias(value, 'richmenu-test', access_token='candidate-dummy'),
            lambda: s.richmenu_delete_alias(value, access_token='candidate-dummy'),
            lambda: s.audience_add_users(value, [], access_token='candidate-dummy'),
            lambda: s.audience_delete_ex(value, access_token='candidate-dummy'),
        )

    def test_untrusted_path_identifiers_never_reach_http(self):
        from ..models import line_api_service
        with patch.object(line_api_service, 'http_requests') as http:
            for value in ('../message/broadcast', 'x/y', 'x?x=1', 'x#fragment',
                          '%2f..%2f', '..', '.', '', 'x\\y', '\nx', None, True, 'x' * 129):
                for index, operation in enumerate(self._operations(value)):
                    with self.subTest(case=index, value=value), self.assertRaises(ValidationError):
                        operation()
            self.assertEqual(http.mock_calls, [], 'No credential-bearing request is allowed')

    def test_valid_profile_and_integer_audience_keep_paths_and_headers(self):
        from ..models import line_api_service
        response = MagicMock(status_code=200, text='{}')
        response.json.return_value = {'displayName': 'Candidate'}
        uid = 'U' + 'a' * 32
        with patch.object(line_api_service.http_requests, 'get', return_value=response) as get:
            self.assertEqual(self.service._get_profile_raw('candidate-dummy', uid)[0]['displayName'], 'Candidate')
        self.assertEqual(urlsplit(get.call_args.args[0]).path, '/v2/bot/profile/' + uid)
        self.assertEqual(get.call_args.kwargs['headers']['Authorization'], 'Bearer candidate-dummy')
        with patch.object(line_api_service.http_requests, 'delete', return_value=response) as delete:
            self.assertTrue(self.service.audience_delete_ex(123, access_token='candidate-dummy')[0])
        self.assertEqual(urlsplit(delete.call_args.args[0]).path, '/v2/bot/audienceGroup/123')

    def test_existing_credential_and_identity_methods_remain_private(self):
        for model, names in (
            ('line.api.service', ('get_access_token', 'push', 'broadcast', 'richmenu_clear_default')),
            ('line.user', ('bind_partner', 'create_or_update_from_liff', 'create_or_update_from_webhook')),
        ):
            for name in names:
                with self.subTest(model=model, method=name), self.assertRaises(AccessError):
                    get_public_method(self.env[model], name)
