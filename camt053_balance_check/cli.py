"""Command line interface for the statement checker."""
import os
import stat
import sys

from . import LIMIT, DecodedText, Failure, check_text, decode, file_error


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) != 2:
        code, output = file_error('usage', 'arguments')
    else:
        try:
            if argv[1] == '-':
                data = sys.stdin.buffer.read(LIMIT + 1)
            else:
                mode = os.lstat(argv[1]).st_mode
                if not stat.S_ISREG(mode):
                    raise OSError('not a regular file')
                with open(argv[1], 'rb') as stream:
                    data = stream.read(LIMIT + 1)
            source = decode(data)
            code, output = check_text(DecodedText(source, len(data)))
        except Failure as exc:
            code, output = file_error(*str(exc).split(' ', 1))
        except OSError:
            code, output = file_error('read', 'unreadable')
    sys.stdout.write(output)
    return code
