import os, sys
import os as _os
sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import test_accounts as T
part = sys.argv[1]
if part == 'r':
    T.redesign_suite(os.environ['PG_TEST_URL'], 'postgres')
    print('PASSED: %d FAILED: %d' % (len(T.PASSED), len(T.FAILED)))
    if T.FAILED:
        print('FAILURES:'); [print(' -', f) for f in T.FAILED]
        sys.exit(1)
    sys.exit(0)
getattr(T, 'account_suite_%s' % part)(os.environ['PG_TEST_URL'], 'postgres')
print('PASSED: %d FAILED: %d' % (len(T.PASSED), len(T.FAILED)))
if T.FAILED:
    print('FAILURES:'); [print(' -', f) for f in T.FAILED]
    sys.exit(1)
