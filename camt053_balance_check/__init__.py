"""Check saved camt.053 statements without external dependencies."""
import re
from decimal import Decimal, localcontext
from xml.parsers import expat

LIMIT = 2000000
NS = 'urn:iso:std:iso:20022:tech:xsd:camt.053.001.'
MAG = re.compile(r'[0-9]+(?:\.[0-9]+)?\Z')
CCY = re.compile(r'[A-Z]{3}\Z')


class Failure(Exception):
    pass


class Node:
    def __init__(self, name, attrs):
        self.name, self.attrs, self.children, self.parts = name, attrs, [], []

    @property
    def text(self):
        return ''.join(self.parts)

    def child(self, name):
        return next((c for c in self.children if c.name == name), None)

    def path(self, *names):
        node = self
        for name in names:
            node = node.child(name) if node else None
        return node

    def all(self, name):
        return [c for c in self.children if c.name == name]


def text(node):
    return node.text if node is not None else None


def currency(node):
    if node is None:
        return None
    return next((v for k, v in node.attrs.items() if k.split(' ')[-1] == 'Ccy'), None)


def valid_ccy(value):
    return value is not None and CCY.fullmatch(value) is not None


def magnitude(value):
    if value is None or not MAG.fullmatch(value):
        return False
    parts = value.split('.')
    return sum(map(len, parts)) <= 18 and (len(parts) == 1 or len(parts[1]) <= 5)


def money(value):
    if not value:
        return '0'
    s = format(value, 'f')
    return s.rstrip('0').rstrip('.') if '.' in s else s


def file_error(code, reason):
    return 2, 'file error %s %s\nverdict error\n' % (code, reason)


def decode(data):
    if len(data) > LIMIT:
        raise Failure('limit file')
    try:
        if data.startswith((b'\xff\xfe', b'\xfe\xff')):
            result = data.decode('utf-16')
        else:
            if b'\0' in data:
                raise Failure('unsafe-xml nul')
            declaration = re.match(br'\s*<\?xml\b[^?]*\?>', data[:240].removeprefix(b'\xef\xbb\xbf'), re.I)
            if declaration:
                enc = re.search(br'\bencoding\s*=\s*[\'"]([^\'"]+)[\'"]', declaration.group(), re.I)
                if enc and enc.group(1).upper() not in (b'UTF-8', b'US-ASCII'):
                    raise Failure('encoding encoding')
                codec = 'ascii' if enc and enc.group(1).upper() == b'US-ASCII' else 'utf-8-sig'
            else:
                codec = 'utf-8-sig'
            result = data.decode(codec)
    except UnicodeError:
        raise Failure('encoding encoding')
    return result


def parse(source):
    if '\0' in source:
        raise Failure('unsafe-xml nul')
    if '<!DOCTYPE' in source.upper():
        raise Failure('unsafe-xml doctype')
    if '<!ENTITY' in source.upper():
        raise Failure('unsafe-xml entity')
    stack, roots = [], []
    namespace = [None]
    counts = [0, 0, 0]
    def start(name, attrs):
        if len(stack) >= 128:
            raise Failure('limit depth')
        uri, sep, local = name.rpartition(' ')
        if not stack:
            namespace[0] = uri
        own = uri == namespace[0]
        node = Node(local if own else None, attrs)
        if stack:
            stack[-1].children.append(node)
        else:
            roots.append(node)
        stack.append(node)
        if namespace[0] in (NS + '02', NS + '08'):
            path = [n.name for n in stack]
            if path == ['Document', 'BkToCstmrStmt', 'Stmt']:
                counts[0] += 1
                counts[2] = 0
                if counts[0] > 500:
                    raise Failure('limit statements')
            if path == ['Document', 'BkToCstmrStmt', 'Stmt', 'Ntry']:
                counts[1] += 1
                counts[2] += 1
                if counts[1] > 20000 or counts[2] > 5000:
                    raise Failure('limit entries')
    def end(name):
        stack.pop()
    def chars(value):
        if stack:
            stack[-1].parts.append(value)
    def entity(*args):
        raise Failure('unsafe-xml entity')
    try:
        parser = expat.ParserCreate(namespace_separator=' ')
        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.CharacterDataHandler = chars
        parser.EntityDeclHandler = entity
        parser.Parse(source, True)
    except RecursionError:
        raise Failure('limit depth')
    except expat.ExpatError:
        raise Failure('xml not xml')
    uri = namespace[0]
    if uri not in (NS + '02', NS + '08'):
        reason = 'camt.052' if 'camt.052' in uri else 'camt.054' if 'camt.054' in uri else 'namespace'
        raise Failure('not-camt053 ' + reason)
    root = roots[0]
    body = root.child('BkToCstmrStmt')
    if root.name != 'Document' or body is None:
        raise Failure('not-camt053 root')
    statements = body.all('Stmt')
    if not statements:
        raise Failure('no-statement statements=0')
    return uri[-2:], statements


def entry_info(entry):
    amt = entry.child('Amt')
    value, ccy = text(amt), currency(amt)
    status = entry.child('Sts')
    cd = status.child('Cd') if status else None
    prop = status.child('Prtry') if status else None
    status_bad = status is None or (cd is not None and prop is not None)
    booked = not status_bad and prop is None and (text(cd) if cd is not None else status.text.strip()) == 'BOOK'
    pending = not status_bad and not booked
    ind = text(entry.child('CdtDbtInd'))
    rev = text(entry.child('RvslInd'))
    if amt is None:
        reason = 'amount-missing'
    elif ccy is None:
        reason = 'amount-form'
    elif value.startswith('-'):
        reason = 'amount-negative' if magnitude(value[1:]) else 'amount-form'
    elif not MAG.fullmatch(value):
        reason = 'amount-form'
    elif not magnitude(value):
        reason = 'amount-limit'
    elif ind not in ('CRDT', 'DBIT'):
        reason = 'indicator'
    elif status_bad:
        reason = 'status-missing'
    elif rev is not None and rev not in ('true', 'false', '1', '0'):
        reason = 'reversal-form'
    else:
        reason = None
    details = []
    for group in entry.all('NtryDtls'):
        for detail in group.all('TxDtls'):
            direct = detail.child('Amt')
            inner = detail.path('AmtDtls', 'TxAmt', 'Amt')
            chosen = direct if direct is not None else inner
            val, cur = text(chosen), currency(chosen)
            usable = magnitude(val) and valid_ccy(cur)
            if usable and direct is not None and inner is not None:
                other = text(inner)
                if not magnitude(other) or Decimal(val) != Decimal(other):
                    usable = False
            details.append((Decimal(val) if usable else None, cur if usable else None))
    return {'value': value, 'ccy': ccy, 'reason': reason, 'booked': booked, 'pending': pending, 'ind': ind, 'details': details}


def balance_info(balance):
    amt = balance.child('Amt')
    value, cur = text(amt), currency(amt)
    ind = text(balance.child('CdtDbtInd'))
    if not magnitude(value) or cur is None or ind not in ('CRDT', 'DBIT'):
        return None
    return (Decimal(value) * (-1 if ind == 'DBIT' else 1), cur)


def check_statements(version, statements):
    lines, entries_total, reconciled, chains = [], 0, 0, {}
    for index, stmt in enumerate(statements, 1):
        acct = stmt.child('Acct')
        ident_node = acct.path('Id', 'IBAN') if acct else None
        if ident_node is None:
            ident_node = acct.path('Id', 'Othr', 'Id') if acct else None
        ident = text(ident_node)
        valid_id = ident is not None and re.fullmatch(r'[A-Za-z0-9]{1,34}', ident) is not None
        account = ident if valid_id else '-'
        prefix = 'stmt %d account %s ' % (index, account)
        def emit(level, message):
            lines.append(prefix + level + ' ' + message)
        page = stmt.child('StmtPgntn')
        page_num = text(page.child('PgNb')) if page else None
        last = text(page.child('LastPgInd')) if page else None
        page_valid = page_num is not None and re.fullmatch(r'[0-9]{1,5}', page_num) is not None
        paginated = page is not None and not (page_valid and int(page_num) == 1 and last in ('true', '1'))
        if not valid_id and not paginated:
            emit('error', 'account-form characters')
        if paginated:
            emit('info', 'paginated-not-checked page=%s last=%s' % (page_num if page_valid else '-', last if last in ('true', 'false', '1', '0') else 'bad'))
        balances = {'OPBD': [], 'CLBD': []}
        for bal in stmt.all('Bal'):
            typ = bal.path('Tp', 'CdOrPrtry')
            cd = typ.child('Cd') if typ else None
            if cd is not None and typ.child('Prtry') is None and text(cd) in balances:
                balances[text(cd)].append(balance_info(bal))
        entries = [entry_info(e) for e in stmt.all('Ntry')]
        entries_total += len(entries)
        account_ccy = text(acct.child('Ccy')) if acct else None
        candidates = [(account_ccy, 'account', account_ccy is not None)]
        for kind in ('OPBD', 'CLBD'):
            candidates.extend((b[1], 'balance', True) for b in balances[kind] if b is not None)
        for i, entry in enumerate(entries, 1):
            candidates.append((entry['ccy'], 'entry=%d' % i, entry['ccy'] is not None))
            candidates.extend((cur, 'detail=%d' % i, True) for _, cur in entry['details'] if cur is not None)
        reference = next((cur for cur, _, _ in candidates if valid_ccy(cur)), None)
        if reference is None and any(present and cur is not None for cur, _, present in candidates):
            emit('error', 'currency-invalid')
        mismatch = next((where for cur, where, present in candidates if reference is not None and present and cur != reference), None)
        if mismatch:
            emit('error', 'currency-mismatch ' + mismatch)
        missing = [k for k in ('OPBD', 'CLBD') if not balances[k] or not any(b is not None for b in balances[k])]
        duplicates = [k for k in ('OPBD', 'CLBD') if len(balances[k]) > 1]
        if not paginated:
            if missing:
                emit('error', 'balance-missing ' + ' '.join(missing))
            for kind in duplicates:
                emit('error', 'balance-duplicate ' + kind)
            for i, entry in enumerate(entries, 1):
                if entry['reason']:
                    emit('error', 'bad-entry entry=%d %s' % (i, entry['reason']))
            pending = sum(e['pending'] for e in entries)
            if pending:
                emit('info', 'entries-not-booked count=%d' % pending)
        eligible = (not paginated and not mismatch and not missing and not duplicates and reference is not None and all(balances[k][0] is not None and balances[k][0][1] == reference for k in balances) and (account_ccy is None or account_ccy == reference))
        chain = eligible and valid_id
        no_bad = all(e['reason'] is None for e in entries)
        if eligible and no_bad:
            opening, closing = balances['OPBD'][0][0], balances['CLBD'][0][0]
            computed = opening + sum((Decimal(e['value']) * (-1 if e['ind'] == 'DBIT' else 1) for e in entries if e['booked']), Decimal(0))
            if computed == closing:
                if chain:
                    reconciled += 1
            else:
                emit('error', 'balance-mismatch claimed=%s recomputed=%s difference=%s' % (money(closing), money(computed), money(computed - closing)))
        for i, entry in enumerate(entries, 1):
            details = entry['details']
            if not details or not magnitude(entry['value']) or not valid_ccy(entry['ccy']) or (reference and entry['ccy'] != reference) or (not paginated and entry['reason']):
                continue
            missing_details = sum(val is None for val, _ in details)
            if missing_details:
                emit('info', 'batch-detail-amount-missing entry=%d details=%d missing=%d' % (i, len(details), missing_details))
            elif not mismatch:
                claimed = Decimal(entry['value'])
                total = sum((val for val, _ in details), Decimal(0))
                if total != claimed:
                    emit('error', 'batch-sum-mismatch entry=%d claimed=%s details=%s difference=%s' % (i, money(claimed), money(total), money(total - claimed)))
        if chain:
            opening, closing = balances['OPBD'][0][0], balances['CLBD'][0][0]
            seq_text = text(stmt.child('ElctrncSeqNb'))
            seq = int(seq_text) if seq_text is not None and re.fullmatch(r'[0-9]{1,18}', seq_text) else None
            key = (ident, reference)
            if key in chains:
                previous, prior_seq = chains[key]
                if previous != opening:
                    emit('error', 'continuity-gap previous=%s opening=%s' % (money(previous), money(opening)))
                if prior_seq is not None and seq is not None and seq != prior_seq + 1:
                    emit('error', 'seq-gap previous=%d next=%d' % (prior_seq, seq))
            chains[key] = (closing, seq)
    failed = any(' error ' in line for line in lines)
    lines.append('totals statements=%d entries=%d reconciled=%d version=%s' % (len(statements), entries_total, reconciled, version))
    lines.append('verdict ' + ('fail' if failed else 'pass'))
    return (1 if failed else 0), '\n'.join(lines) + '\n'


class DecodedText(str):
    """Decoded input retaining its original size for the byte limit."""
    def __new__(cls, value, byte_length):
        result = super().__new__(cls, value)
        result.byte_length = byte_length
        return result


def check_text(source):
    try:
        size = getattr(source, 'byte_length', None)
        if size is None:
            size = len(source.encode('utf-8'))
        if size > LIMIT:
            raise Failure('limit file')
        with localcontext() as context:
            context.prec = 40
            version, statements = parse(source)
            return check_statements(version, statements)
    except UnicodeError:
        return file_error('encoding', 'encoding')
    except Failure as exc:
        return file_error(*str(exc).split(' ', 1))
    except RecursionError:
        return file_error('limit', 'depth')


def check_bytes(data):
    try:
        source = decode(data)
        return check_text(DecodedText(source, len(data)))
    except Failure as exc:
        return file_error(*str(exc).split(' ', 1))
