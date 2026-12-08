import decimal
import unittest
from unittest.mock import patch

from camt053_balance_check import check_text
from tests.test_checker import bal, cli, document, entry, statement, PASS, NS


def result(lines='', entries=0, reconciled=0, statements=1, version='08', fail=True):
    return (1 if fail else 0, lines + 'totals statements=%d entries=%d reconciled=%d version=%s\nverdict %s\n' % (statements, entries, reconciled, version, 'fail' if fail else 'pass'))


def detail(amount='10', ccy='EUR'):
    return '<NtryDtls><TxDtls><Amt Ccy="%s">%s</Amt></TxDtls></NtryDtls>' % (ccy, amount)


class AcceptanceTests(unittest.TestCase):
    def test_seam_and_decimal_context(self):
        expected = (1, 'substituted\n')
        with patch('camt053_balance_check.cli.check_text', return_value=expected) as check:
            self.assertEqual(cli(document(statement()).encode()), expected)
            check.assert_called_once()
        with decimal.localcontext() as ctx:
            ctx.prec = 6
            self.assertEqual(check_text(document(statement())), (0, PASS))
            self.assertEqual(ctx.prec, 6)

    def test_invalid_id_still_reports_balance_mismatch(self):
        lines = 'stmt 1 account - error account-form characters\nstmt 1 account - error balance-mismatch claimed=10 recomputed=0 difference=-10\n'
        self.assertEqual(check_text(document(statement(account='BAD!', closing='10'))), result(lines))

    def test_boundary_counts(self):
        z = statement(account='A')
        self.assertEqual(check_text(document(z * 500)), result(statements=500, reconciled=500, fail=False))
        self.assertEqual(check_text(document(z * 501)), (2, 'file error limit statements\nverdict error\n'))
        one = entry('1')
        s = statement(one * 5000, account='A', closing='5000')
        self.assertEqual(check_text(document(s)), result(entries=5000, reconciled=1, fail=False))
        four = ''.join(statement(one * 5000, account=a, closing='5000') for a in 'ABCD')
        self.assertEqual(check_text(document(four)), result(statements=4, entries=20000, reconciled=4, fail=False))
        self.assertEqual(check_text(document(four + statement(one, account='E'))), (2, 'file error limit entries\nverdict error\n'))
        self.assertEqual(check_text('<D>' * 128 + '</D>' * 128), (2, 'file error not-camt053 namespace\nverdict error\n'))

    def test_document_errors(self):
        cases = [('<!ENTITY x "y"><a/>', 'unsafe-xml entity'), ('<!DoCtYpE foo><a/>', 'unsafe-xml doctype'), ('<!DOCTYPE a [<!ENTITY x "y">]><a/>', 'unsafe-xml doctype'), ('not xml', 'xml not xml'), (document(statement()).replace('camt.053', 'camt.052'), 'not-camt053 camt.052'), (document(statement()).replace('camt.053', 'camt.054'), 'not-camt053 camt.054'), ('<Stmt xmlns="%s"/>' % NS, 'not-camt053 root'), ('<Document xmlns="%s"/>' % NS, 'not-camt053 root'), (document(''), 'no-statement statements=0'), ('<Document xmlns="urn:other">' + '<Stmt/>' * 501 + '</Document>', 'not-camt053 namespace')]
        for source, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(check_text(source), (2, 'file error %s\nverdict error\n' % reason))

    def test_bytes(self):
        z = document(statement())
        for data in [b'\xff\xfe' + z.encode('utf-16-le'), b'\xfe\xff' + z.encode('utf-16-be'), ('<?xml version="1.0" encoding="US-ASCII"?>' + z).encode()]:
            self.assertEqual(cli(data), (0, PASS))
        for data, reason in [(b'\0' * 2000001, 'limit file'), (b'\xff\xfe\0\0', 'unsafe-xml nul'), (b'<?xml version="1.0" encoding="ISO-8859-1"?><a/>', 'encoding encoding')]:
            self.assertEqual(cli(data), (2, 'file error %s\nverdict error\n' % reason))
        self.assertEqual(cli(b'', ['prog', 'a', 'b']), (2, 'file error usage arguments\nverdict error\n'))
        self.assertEqual(cli(b'', ['prog', '.']), (2, 'file error read unreadable\nverdict error\n'))

    def test_entry_validation(self):
        cases = [(entry(a), 'amount-form') for a in ('', ' 10', '١', '1,00', '1e2', '10.', '.5', '+10', '-' + '1'*19)]
        cases += [(entry('-10.00').replace(' Ccy="EUR"', ''), 'amount-form'), (entry('1'*19).replace(' Ccy="EUR"', ''), 'amount-form'), (entry().replace('<Amt Ccy="EUR">10</Amt>', ''), 'amount-missing'), (entry(indicator='CRDT '), 'indicator'), (entry().replace('<CdtDbtInd>CRDT</CdtDbtInd>', ''), 'indicator'), (entry(status=''), 'status-missing'), (entry(status='<Sts><Cd>BOOK</Cd><Prtry>x</Prtry></Sts>'), 'status-missing'), (entry(extra='<RvslInd>TRUE</RvslInd>'), 'reversal-form'), (entry('-10.00', indicator='NOPE'), 'amount-negative')]
        for e, reason in cases:
            with self.subTest(entry=e):
                self.assertEqual(check_text(document(statement(e))), result('stmt 1 account ACCT1 error bad-entry entry=1 %s\n' % reason, entries=1))
        for status in ('<Sts><Prtry>x</Prtry></Sts>', '<Sts><Cd>book</Cd></Sts>'):
            self.assertEqual(check_text(document(statement(entry(status=status)))), result('stmt 1 account ACCT1 info entries-not-booked count=1\n', entries=1, reconciled=1, fail=False))
        for e, opening, closing in [(entry('50.00'), '0', '50'), (entry('20.00', indicator='DBIT'), '50', '30'), (entry(extra='<RvslInd>1</RvslInd>'), '0', '10')]:
            self.assertEqual(check_text(document(statement(e, opening=opening, closing=closing))), result(entries=1, reconciled=1, fail=False))

    def test_counted_balances(self):
        base = statement()
        op, cl = bal('OPBD'), bal('CLBD')
        cases = [(base.replace(op, '').replace(cl, bal('CLAV')), 'balance-missing OPBD CLBD\n'), (base.replace(cl, '').replace(op, op + bal('OPBD', '1')), 'balance-missing CLBD\nstmt 1 account ACCT1 error balance-duplicate OPBD\n'), (base.replace(op, op+op).replace(cl, cl+cl), 'balance-duplicate OPBD\nstmt 1 account ACCT1 error balance-duplicate CLBD\n'), (base.replace(op, bal('OPBD', indicator='CRDT ')), 'balance-missing OPBD\n'), (base.replace(op, bal('OPBD', 'abc')), 'balance-missing OPBD\n'), (base.replace(op, op.replace(' Ccy="EUR"', '')), 'balance-missing OPBD\n'), (base.replace(op, op.replace('<Cd>OPBD</Cd>', '<Cd>OPBD</Cd><Prtry>x</Prtry>')), 'balance-missing OPBD\n'), (base.replace(op, op.replace('<Cd>OPBD</Cd>', '<Prtry>OPBD</Prtry>')).replace(cl, ''), 'balance-missing OPBD CLBD\n')]
        for s, line in cases:
            with self.subTest(line=line):
                self.assertEqual(check_text(document(s)), result('stmt 1 account ACCT1 error ' + line))
        ignored = ''.join(bal(c, ccy='usd', indicator='bad') for c in ('CLAV', 'ITBD', 'FWAV', 'PRCD', 'INFO'))
        self.assertEqual(check_text(document(statement(ignored))), (0, PASS))

    def test_currencies_and_details(self):
        cases = [(statement(entry(ccy='USD', extra=detail('4', 'USD')) + entry(ccy='GBP', extra=detail('4', 'GBP'))), 'currency-mismatch entry=1', 2), (statement().replace(bal('OPBD'), bal('OPBD', ccy='USD')), 'currency-mismatch balance', 0), (statement().replace(bal('OPBD'), bal('OPBD', ccy='usd')), 'currency-mismatch balance', 0), (statement(entry(extra=detail('10', 'USD')), closing='10'), 'currency-mismatch detail=1', 1), (statement(entry(ccy='USD', extra=detail('10', 'eur'))), 'currency-mismatch entry=1', 1)]
        for s, msg, count in cases:
            self.assertEqual(check_text(document(s)), result('stmt 1 account ACCT1 error %s\n' % msg, entries=count))
        s = statement(entry('100', extra=detail('50')) + entry(extra='<NtryDtls><TxDtls><Amt>10</Amt></TxDtls></NtryDtls>')).replace('<Ccy>EUR</Ccy>', '<Ccy>usd</Ccy>')
        lines = 'stmt 1 account ACCT1 error currency-mismatch account\nstmt 1 account ACCT1 info batch-detail-amount-missing entry=2 details=1 missing=1\n'
        self.assertEqual(check_text(document(s)), result(lines, entries=2))
        inner = '<AmtDtls><TxAmt><Amt Ccy="EUR">10.0</Amt></TxAmt></AmtDtls>'
        for direct, expected in [('<Amt Ccy="EUR">10.00</Amt>', ''), ('<Amt Ccy="EUR">nope</Amt>', 'stmt 1 account ACCT1 info batch-detail-amount-missing entry=1 details=1 missing=1\n'), ('<Amt Ccy="EUR">9</Amt>', 'stmt 1 account ACCT1 info batch-detail-amount-missing entry=1 details=1 missing=1\n'), ('', '')]:
            d = '<NtryDtls><TxDtls><InstdAmt><Amt Ccy="USD">1</Amt></InstdAmt>' + direct + inner + '</TxDtls></NtryDtls>'
            self.assertEqual(check_text(document(statement(entry(extra=d), closing='10'))), result(expected, entries=1, reconciled=1, fail=False))
        self.assertEqual(check_text(document(statement(entry(extra='<NtryDtls><Btch><TtlAmt Ccy="USD">1</TtlAmt></Btch></NtryDtls>'), closing='10'))), result(entries=1, reconciled=1, fail=False))

    def test_pagination(self):
        for number, last, shown in [('00001', 'false', '00001'), ('abc', 'false', '-'), ('123456', 'false', '-'), ('\n', 'false', '-'), ('0', 'true', '0'), ('1', '0', '1'), ('1', 'TRUE', '1'), ('1', None, '1'), ('2', 'true', '2')]:
            page = '<StmtPgntn><PgNb>%s</PgNb>%s</StmtPgntn>' % (number, '<LastPgInd>%s</LastPgInd>' % last if last is not None else '')
            line = 'stmt 1 account ACCT1 info paginated-not-checked page=%s last=%s\n' % (shown, last if last in ('true', 'false', '1', '0') else 'bad')
            self.assertEqual(check_text(document(statement(extra=page))), result(line, fail=False))
        for number, last in [('00001', 'true'), ('1', '1')]:
            page = '<StmtPgntn><PgNb>%s</PgNb><LastPgInd>%s</LastPgInd></StmtPgntn>' % (number, last)
            self.assertEqual(check_text(document(statement(extra=page))), (0, PASS))
        page = '<StmtPgntn><PgNb>1</PgNb><LastPgInd>false</LastPgInd></StmtPgntn>'
        line = 'stmt 1 account ACCT1 info paginated-not-checked page=1 last=false\n'
        for e in (entry('100.00', indicator='NOPE', extra=detail('50')), entry('100.00', status='', extra=detail('50')), entry('100.00', extra='<RvslInd>TRUE</RvslInd>'+detail('50'))):
            self.assertEqual(check_text(document(statement(e, extra=page))), result(line + 'stmt 1 account ACCT1 error batch-sum-mismatch entry=1 claimed=100 details=50 difference=-50\n', entries=1))
        for e in (entry('-100.00', extra=detail('50')), entry('abc', extra='<NtryDtls><TxDtls/></NtryDtls>'), entry(extra=detail('50')).replace('<Amt Ccy="EUR">10</Amt>', '', 1)):
            self.assertEqual(check_text(document(statement(e, extra=page))), result(line, entries=1, fail=False))

    def test_chains(self):
        def seq(n, **kwargs):
            return statement(extra='<ElctrncSeqNb>%s</ElctrncSeqNb>' % n, **kwargs)
        for a, b, msg in [('0002', '3', ''), ('0002', '0002', 'stmt 2 account ACCT1 error seq-gap previous=2 next=2\n'), ('5', '4', 'stmt 2 account ACCT1 error seq-gap previous=5 next=4\n'), ('1', '1.5', ''), ('1', '1'*19, '')]:
            self.assertEqual(check_text(document(seq(a)+seq(b))), result(msg, statements=2, reconciled=2, fail=bool(msg)))
        self.assertEqual(check_text(document(seq('1')+seq('99', account='ACCT2')+seq('2'))), result(statements=3, reconciled=3, fail=False))
        self.assertEqual(check_text(document(seq('1')+seq('9', account='ACCT2'))), result(statements=2, reconciled=2, fail=False))
        self.assertEqual(check_text(document(seq('1')+seq('9').replace('EUR', 'USD'))), result(statements=2, reconciled=2, fail=False))
        lines = 'stmt 2 account ACCT1 error continuity-gap previous=10 opening=0\nstmt 2 account ACCT1 error seq-gap previous=1 next=9\n'
        self.assertEqual(check_text(document(seq('1', opening='10', closing='10')+seq('9'))), result(lines, statements=2, reconciled=2))
        missing = entry().replace('<Amt Ccy="EUR">10</Amt>', '')
        lines = 'stmt 1 account ACCT1 error bad-entry entry=1 amount-missing\nstmt 2 account ACCT1 error continuity-gap previous=50 opening=0\n'
        self.assertEqual(check_text(document(seq('1', body=missing, opening='100', closing='50')+seq('2'))), result(lines, statements=2, entries=1, reconciled=1))

    def test_order_and_format(self):
        d = '<NtryDtls><TxDtls><Amt Ccy="EUR">3</Amt></TxDtls><TxDtls><Amt Ccy="EUR">3</Amt></TxDtls></NtryDtls>'
        s = statement(entry('abc') + entry(status='<Sts>PDNG</Sts>', extra=d), account='BAD!').replace(bal('OPBD'), '').replace(bal('CLBD'), '')
        lines = 'stmt 1 account - error account-form characters\nstmt 1 account - error balance-missing OPBD CLBD\nstmt 1 account - error bad-entry entry=1 amount-form\nstmt 1 account - info entries-not-booked count=1\nstmt 1 account - error batch-sum-mismatch entry=2 claimed=10 details=6 difference=-4\n'
        self.assertEqual(check_text(document(s)), result(lines, entries=2))
        d = '<NtryDtls><TxDtls><Amt Ccy="EUR">00.50</Amt></TxDtls><TxDtls><Amt Ccy="EUR">10.00</Amt></TxDtls></NtryDtls>'
        s = statement(closing='100.50') + statement(entry('10.10', extra=d), opening='00.50', closing='10.60')
        lines = 'stmt 1 account ACCT1 error balance-mismatch claimed=100.5 recomputed=0 difference=-100.5\nstmt 2 account ACCT1 error batch-sum-mismatch entry=1 claimed=10.1 details=10.5 difference=0.4\nstmt 2 account ACCT1 error continuity-gap previous=100.5 opening=0.5\n'
        self.assertEqual(check_text(document(s)), result(lines, statements=2, entries=1, reconciled=1))

    def test_account_and_xml_cases(self):
        missing = entry().replace('<Amt Ccy="EUR">10</Amt>', '')
        iban = statement(missing, account='BAD!').replace('<Othr><Id>BAD!</Id></Othr>', '<IBAN>ACCT1</IBAN><Othr><Id>BAD!</Id></Othr>')
        self.assertEqual(check_text(document(iban)), result('stmt 1 account ACCT1 error bad-entry entry=1 amount-missing\n', entries=1))
        self.assertEqual(check_text(document(statement(account='BAD!'))), result('stmt 1 account - error account-form characters\n'))
        page = '<StmtPgntn><PgNb>2</PgNb><LastPgInd>false</LastPgInd></StmtPgntn>'
        self.assertEqual(check_text(document(statement(account='BAD!', extra=page))), result('stmt 1 account - info paginated-not-checked page=2 last=false\n', fail=False))
        self.assertEqual(check_text(document(statement().replace('</Stmt>', '<ignored>A&amp;B&lt;&gt;&quot;&apos;</ignored><Ntry xmlns="urn:other"/></Stmt>')+'<Stmt xmlns="urn:other"/>')), (0, PASS))
        self.assertEqual(check_text(document(statement()).replace('><', '>\r\n<')), (0, PASS))
        self.assertEqual(check_text(document(statement(entry('1', ccy='EUR ')))), result('stmt 1 account ACCT1 error currency-mismatch entry=1\n', entries=1))

    def test_sample_outputs_and_codes(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent / 'samples'
        for name in ('clean-001-08', 'clean-001-02', 'reversal', 'two-statement', 'balance-mismatch'):
            with self.subTest(name=name):
                expected = (root / (name + '.out')).read_text(encoding='utf-8')
                self.assertEqual(check_text((root / (name + '.xml')).read_text(encoding='utf-8')), (1 if name == 'balance-mismatch' else 0, expected))
