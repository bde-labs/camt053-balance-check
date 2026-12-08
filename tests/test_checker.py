import contextlib
import io
import random
import stat
import unittest
from unittest.mock import patch

from camt053_balance_check import check_text
from camt053_balance_check.cli import main

NS = 'urn:iso:std:iso:20022:tech:xsd:camt.053.001.08'
PASS = 'totals statements=1 entries=0 reconciled=1 version=08\nverdict pass\n'


def bal(kind, value='0', ccy='EUR', indicator='CRDT'):
    return '<Bal><Tp><CdOrPrtry><Cd>%s</Cd></CdOrPrtry></Tp><Amt Ccy="%s">%s</Amt><CdtDbtInd>%s</CdtDbtInd></Bal>' % (kind, ccy, value, indicator)


def entry(amount='10', ccy='EUR', indicator='CRDT', status='<Sts>BOOK</Sts>', extra=''):
    return '<Ntry><Amt Ccy="%s">%s</Amt><CdtDbtInd>%s</CdtDbtInd>%s%s</Ntry>' % (ccy, amount, indicator, status, extra)


def statement(body='', account='ACCT1', opening='0', closing='0', extra=''):
    return '<Stmt><Acct><Id><Othr><Id>%s</Id></Othr></Id><Ccy>EUR</Ccy></Acct>%s%s%s%s</Stmt>' % (account, extra, bal('OPBD', opening), body, bal('CLBD', closing))


def document(body):
    return '<Document xmlns="%s"><BkToCstmrStmt>%s</BkToCstmrStmt></Document>' % (NS, body)


def cli(data, argv=None):
    stream = io.TextIOWrapper(io.BytesIO(data), encoding='utf-8')
    out = io.StringIO()
    with patch('sys.stdin', stream), contextlib.redirect_stdout(out):
        code = main(['prog', '-'] if argv is None else argv)
    return code, out.getvalue()


class CheckerTests(unittest.TestCase):
    def test_clean_and_namespace(self):
        self.assertEqual(check_text(document(statement())), (0, PASS))
        self.assertEqual(check_text(document(statement() + '<Stmt xmlns="urn:other"/>')), (0, PASS))
        self.assertEqual(check_text('<a/>'), (2, 'file error not-camt053 namespace\nverdict error\n'))

    def test_entry_reasons_and_status(self):
        for amount, reason in [('abc', 'amount-form'), ('-10', 'amount-negative'), ('1'*19, 'amount-limit'), ('1.000000', 'amount-limit'), ('1 ', 'amount-form')]:
            with self.subTest(amount=amount):
                expected = 'stmt 1 account ACCT1 error bad-entry entry=1 %s\ntotals statements=1 entries=1 reconciled=0 version=08\nverdict fail\n' % reason
                self.assertEqual(check_text(document(statement(entry(amount)))), (1, expected))
        expected = 'stmt 1 account ACCT1 info entries-not-booked count=1\ntotals statements=1 entries=1 reconciled=1 version=08\nverdict pass\n'
        self.assertEqual(check_text(document(statement(entry(status='<Sts>book</Sts>')))), (0, expected))

    def test_batch_and_page(self):
        detail = '<NtryDtls><TxDtls><Amt Ccy="EUR">3</Amt></TxDtls></NtryDtls>'
        page = '<StmtPgntn><PgNb>00001</PgNb><LastPgInd>false</LastPgInd></StmtPgntn>'
        expected = 'stmt 1 account ACCT1 info paginated-not-checked page=00001 last=false\nstmt 1 account ACCT1 error batch-sum-mismatch entry=1 claimed=10 details=3 difference=-7\ntotals statements=1 entries=1 reconciled=0 version=08\nverdict fail\n'
        self.assertEqual(check_text(document(statement(entry(extra=detail, indicator='NOPE'), extra=page))), (1, expected))
        self.assertEqual(check_text(document(statement(extra=page.replace('false', 'true')))), (0, PASS))

    def test_invalid_currency_fails_closed(self):
        source = document(statement(entry(ccy='eur'), closing='99')).replace('EUR', 'eur')
        expected = 'stmt 1 account ACCT1 error currency-invalid\ntotals statements=1 entries=1 reconciled=0 version=08\nverdict fail\n'
        self.assertEqual(check_text(source), (1, expected))

    def test_currency_and_chain(self):
        expected = 'stmt 1 account ACCT1 error currency-mismatch entry=1\ntotals statements=1 entries=1 reconciled=0 version=08\nverdict fail\n'
        self.assertEqual(check_text(document(statement(entry(ccy='USD')))), (1, expected))
        s1 = statement(extra='<ElctrncSeqNb>0002</ElctrncSeqNb>', closing='10')
        s2 = statement(extra='<ElctrncSeqNb>2</ElctrncSeqNb>')
        expected = 'stmt 1 account ACCT1 error balance-mismatch claimed=10 recomputed=0 difference=-10\nstmt 2 account ACCT1 error continuity-gap previous=10 opening=0\nstmt 2 account ACCT1 error seq-gap previous=2 next=2\ntotals statements=2 entries=0 reconciled=1 version=08\nverdict fail\n'
        self.assertEqual(check_text(document(s1+s2)), (1, expected))

    def test_bytes_and_safety(self):
        xml = document(statement())
        for data in [xml.encode(), b'\xef\xbb\xbf' + xml.encode(), xml.encode('utf-16')]:
            self.assertEqual(cli(data), (0, PASS))
        for data, error in [(b'\0', 'unsafe-xml nul'), (b'\xff', 'encoding encoding'), (b'<!DOCTYPE a><a/>', 'unsafe-xml doctype'), (b'x' * 2000001, 'limit file')]:
            self.assertEqual(cli(data), (2, 'file error %s\nverdict error\n' % error))
        self.assertEqual(cli(b'', ['prog']), (2, 'file error usage arguments\nverdict error\n'))

    def test_read_and_recursion_errors(self):
        with patch('os.lstat') as lstat, patch('builtins.open') as opened:
            lstat.return_value.st_mode = stat.S_IFLNK
            self.assertEqual(cli(b'', ['prog', 'ignored']), (2, 'file error read unreadable\nverdict error\n'))
            opened.assert_not_called()
            lstat.return_value.st_mode = stat.S_IFREG
            opened.side_effect = OSError('PATHMARKER')
            self.assertEqual(cli(b'', ['prog', 'ignored']), (2, 'file error read unreadable\nverdict error\n'))
        with patch('xml.parsers.expat.ParserCreate', side_effect=RecursionError('nope')):
            self.assertEqual(check_text('<a/>'), (2, 'file error limit depth\nverdict error\n'))

    def test_findings_and_detail_precedence(self):
        detail = '<NtryDtls><TxDtls><Amt Ccy="eur">10</Amt><AmtDtls><TxAmt><Amt Ccy="EUR">10</Amt></TxAmt></AmtDtls></TxDtls></NtryDtls>'
        expected = 'stmt 1 account ACCT1 info batch-detail-amount-missing entry=1 details=1 missing=1\ntotals statements=1 entries=1 reconciled=1 version=08\nverdict pass\n'
        self.assertEqual(check_text(document(statement(entry(extra=detail), closing='10'))), (0, expected))
        pending = entry('abc', status='<Sts>PDNG</Sts>')
        expected = 'stmt 1 account ACCT1 error bad-entry entry=1 amount-form\nstmt 1 account ACCT1 info entries-not-booked count=1\ntotals statements=1 entries=1 reconciled=0 version=08\nverdict fail\n'
        self.assertEqual(check_text(document(statement(pending))), (1, expected))

    def test_limits_and_invalid_document(self):
        self.assertEqual(cli(b'a' * 2000000), (2, 'file error xml not xml\nverdict error\n'))
        self.assertEqual(check_text('<D>' * 129 + '</D>' * 129), (2, 'file error limit depth\nverdict error\n'))
        self.assertEqual(check_text(document(statement() * 501)), (2, 'file error limit statements\nverdict error\n'))
        self.assertEqual(check_text(document(statement(entry('1') * 5001))), (2, 'file error limit entries\nverdict error\n'))
        self.assertEqual(cli(b'<?xml version="1.0" encoding="UTF-16"?><a/>'), (2, 'file error encoding encoding\nverdict error\n'))

    def test_fuzz_bytes(self):
        rng = random.Random(2860)
        for _ in range(300):
            data = bytes(rng.randrange(256) for _ in range(rng.randrange(61)))
            self.assertIn(cli(data)[0], (0, 1, 2))


if __name__ == '__main__':
    unittest.main()
