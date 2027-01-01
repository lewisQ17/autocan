"""Hard limits of the script language. Not settings: scripts cannot change them (only lower a few per script)."""
from __future__ import annotations

# source
MAX_SOURCE_CHARS = 64 * 1024
MAX_LINES = 2000
MAX_TOKENS = 20_000
MAX_NAME_LEN = 128
MAX_STRING_LEN = 500
MAX_NUMBER_LEN = 32
MAX_ERRORS = 20

# structure
MAX_EXPR_DEPTH = 40       # parser recursion (brackets, niet-chains, unary minus)
MAX_TREE_DEPTH = 64       # evaluator recursion (also bounds long a+b+c chains)
MAX_NODES = 2000          # expression nodes in a whole script
MAX_BLOCK_DEPTH = 8
MAX_TRIGGERS = 64
MAX_VARIABLES = 64
MAX_STATEMENTS = 1000

# execution
STEP_BUDGET_TICK = 20_000       # expression nodes per script per tick
MAX_RUN_STATEMENTS = 500        # statements executed by one run
MAX_RUN_SECONDS = 2 * 3600.0    # one run may live this long, wacht included
ACTION_TIMEOUT = 5.0            # seconds for one doe/lees/opname call
TEXT_OUTPUT_MAX = 500
EVENT_QUEUE = 16

# timing, seconds
TICK_SECONDS = 0.1
DEFAULT_COOLDOWN = 5.0
MIN_COOLDOWN = 1.0
MAX_COOLDOWN = 3600.0
MIN_INTERVAL = 1.0
MAX_INTERVAL = 24 * 3600.0
MAX_HOLD = 3600.0
MAX_WAIT = 3600.0
DEFAULT_UNTIL_TIMEOUT = 60.0
MAX_WINDOW = 600.0
MIN_STALE = 1.0
MAX_STALE = 120.0

# rate limits
DEFAULT_PER_MINUTE = 30
MAX_PER_MINUTE = 60
ENGINE_DOE_PER_MINUTE = 20      # all scripts together

# engine buffers
HISTORY_SAMPLES = 3000
RECENT_SAMPLES = 50_000
LOG_ENTRIES = 500
WARNINGS_PER_SCRIPT = 32
WARNING_ACTIVE_SECONDS = 10.0

# dry run
DRY_TICK_SECONDS = 0.25
DRY_MAX_TICKS = 200_000
DRY_MAX_EVENTS = 500_000
DRY_MAX_ENTRIES = 500

# lists, repeat, functions
MAX_LIST = 256
MAX_REPEAT = 100
MAX_FUNCTIONS = 32
MAX_PARAMS = 8
MAX_CALL_DEPTH = 8
MAX_PERSISTED = 32
MAX_LIBS = 8
MAX_TIMERS = 16
MAX_DEBUG_TICKS_PER_STEP = 200_000

# raw frames, tiles, own output
MAX_FRAME_QUEUE = 200
MAX_CONTROLS = 32
MAX_PUBLISHED = 32
MAX_CSV_BYTES = 1024 * 1024
MAX_CSV_FILES = 5
MAX_CSV_COLUMNS = 16
MAX_TEST_RESULTS = 200
UDS_TIMEOUT = 8.0
PUSH_TIMEOUT = 20.0
OUTSIDE_PER_MINUTE = 120        # signals from outside, all names together
DTC_TIMEOUT = 45.0
