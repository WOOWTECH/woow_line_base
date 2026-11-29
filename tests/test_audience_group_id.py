"""audience_add_users keeps a safe URL and the integer id LINE expects."""
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'line_ci')
class TestAudienceGroupId(TransactionCase):
    def setUp(self):
        super().setUp()
        self.service = self.env['line.api.service']
        self.users = ['U' + 'b' * 32]

    def test_add_users_sends_integer_group_id_and_one_path_segment(self):
        from ..models import line_api_service
        response = MagicMock(status_code=200, text='{}')
        for value in (123, '123'):
            with self.subTest(value=value), \
                    patch.object(line_api_service.http_requests, 'put', return_value=response) as put:
                self.assertTrue(self.service.audience_add_users(
                    value, self.users, access_token='candidate-dummy'))
                body = put.call_args_list[-1].kwargs['json']
                self.assertIs(type(body['audienceGroupId']), int)
                self.assertEqual(body['audienceGroupId'], 123)
                self.assertEqual(body['audiences'], [{'id': self.users[0]}])
                for call in put.call_args_list:
                    path = urlsplit(call.args[0]).path
                    self.assertTrue(path.startswith('/v2/bot/audienceGroup/'), path)
                    self.assertNotIn('..', path)
                self.assertEqual(
                    urlsplit(put.call_args_list[0].args[0]).path.split('/').count('123'), 1)

    def test_non_numeric_group_id_is_refused_before_any_request(self):
        from ..models import line_api_service
        with patch.object(line_api_service, 'http_requests') as http:
            for value in ('abc', 'a-1', '-5', '1_2', '12/3', None, True):
                with self.subTest(value=value), self.assertRaises(ValidationError):
                    self.service.audience_add_users(value, self.users, access_token='candidate-dummy')
        self.assertEqual(http.mock_calls, [], 'Refused ids must not reach LINE')
