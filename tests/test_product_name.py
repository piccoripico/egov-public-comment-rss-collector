"""Product identity is consistent across CLI and HTTP requests."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

from pcm import cli, parser
from pcm.client import Client


class ProductName(unittest.TestCase):
    def test_cli_name(self):
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as exit:
            cli.main(['--help'])
        self.assertEqual(exit.exception.code, 0)
        self.assertIn('e-Gov Public Comment RSS Collector', output.getvalue())

    def test_user_agent(self):
        url = parser.FEEDS['notice']
        for client in (Client(),):
            with self.subTest(client=type(client).__module__):
                response = MagicMock()
                response.geturl.return_value = url
                response.read.return_value = b'test'
                response.headers.get_content_type.return_value = 'application/xml'
                response.__enter__.return_value = response
                with patch.object(client.opener, 'open', return_value=response) as request:
                    client.get(url)
                self.assertEqual(request.call_args.args[0].get_header('User-agent').split()[0],
                                 'egov-public-comment-rss-collector/0.1.0')
