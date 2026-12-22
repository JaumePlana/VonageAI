"""Every text the UI shows, in English. A translation replaces this module's values."""

APP = "vccflow"

# Tree, first level
CONTAINERS = {
    "destinations": "Destinations",
    "mappings": "Mappings",
    "plans": "Interaction Plans",
    "skills": "Skills",
    "groups": "Groups",
    "data-sources": "Data Sources",
    "callback-numbers": "Callback Numbers",
    "schedules": "Schedules",
    "audio": "Audio Library",
    "custom-configurations": "Custom Configurations",
}
READING = "reading…"
NOT_AVAILABLE = "could not be read"
NO_NAME = "(no name)"
SETTINGS_READ = "settings read {}"

# States
ONLY_IN = "Only in {}"
DIFFERENT_INSIDE = "Something inside it is different or in one account only"
STATES = {
    "neutral": "Nothing to compare with",
    "equal": "The same in both accounts",
    "different": "Different",
    "unknown": "In both accounts, not compared yet",
}
LEGEND = {
    "equal": "the same",
    "one side": "in one account only",
    "different": "different",
    "unknown": "not compared yet",
}

# Settings
F_NAME = "Name"
F_ID = "ID"
F_DISPLAY_ID = "Display ID"
F_DESCRIPTION = "Description"
F_UPDATED = "Last updated"
F_UPDATED_BY = "Last updated by"
F_PROPERTY = "Property"
F_REPORTING_GROUP = "Reporting group"
F_INITIAL_APPLET = "Initial applet"
F_CLID = "Outbound CLID"
F_CLID_NUMBER = "Outbound CLID number"
F_ALLOW_TRANSFER = "Allow transfer"
F_ALLOW_SCV_TRANSFER = "Allow SCV transfer"
F_DTMF_TRANSFER = "DTMF transfer"
F_NON_VOICE = "External non-voice processing"
F_RESTRICTION = "Applet restriction level"
F_PLAN = "Interaction Plan"
F_TO = "To address"
F_FROM = "From address"
F_OTHER_RULES = "Other rules"
F_PRIORITY = "Priority"
F_TAGS = "Tags"
F_IMPLICIT = "implicit"
F_VALID_FROM = "Valid from"
F_CHANNEL = "Channel"
F_ADDRESS = "Address"
F_ACTIVE = "Active"
F_SERVICE_NAME = "Service name for reporting"
F_DDIS = "Telephony server DDIs"
F_MAX_UNEXPECTED = "Maximum unexpected time"
F_MAX_WRAP_UP = "Maximum wrap-up time"
F_NUMBER = "Number"
F_LANGUAGE = "Language"
F_RECORD = "Record"
F_WITHHOLD = "Withhold CLID"
F_DEFAULT = "Account default"
F_TIMEZONE = "Time zone"
F_DEFAULT_STATUS = "Default status"
F_STATUSES = "Service statuses"
F_24_HOURS = "24-hour format"
F_SPECIAL_DAY = "Special day"
F_DISABLED = "disabled"
F_SIZE = "Size"

NO_DATA_SOURCES = "The account has no Announcer, Set Data Source or Data Connector to read this list from."
NO_CUSTOM_CONFIGURATIONS = "The account has no Data Connector to read this list from."
NAMES_DIFFER = "The names are written differently: '{}' / '{}'"
TYPES_DIFFER = "The applet type is different: {} / {}"

# Panels
CHOOSE = "Choose an account…"
ADD = "Add a new connection…"
CONNECT = "Connect"
DISCONNECT = "Disconnect"
DISCONNECT_TIP = "Empties this panel. It does not log you out of VCC."
LOCKED = "🔒 Read-only"
LOCKED_TIP = "allow_portal_writes is off for this account in accounts.toml: vccflow cannot change it."
UNLOCKED = "🔓 Writes allowed"
UNLOCKED_TIP = "allow_portal_writes is on for this account in accounts.toml. This version of the UI only reads."
CONNECTING = "Connecting…"
WAITING_LOGIN = "Waiting for the login in the browser window…"
READS_LEFT = "{}: {} left to read"
READY = "Ready"

# Login
LOGIN_TITLE = "Portal login"
LOGIN_ASK = "The portal login for '{}' has expired or is missing.\n\nLog in now? A browser window opens for it."
ERROR_TITLE = "'{}' could not be connected"

# New connection
NEW_TITLE = "New connection"
NEW_REGION = "Region *"
NEW_CHOOSE_REGION = "Choose a region…"
REGIONS = {"emea": "EMEA", "nam": "NAM", "apac": "APAC"}
NEW_ACCOUNT = "Account *"
NEW_ACCOUNT_TIP = "The VCC account's name as the portal shows it. vccflow refuses a login to any other account."
NEW_ALIAS = "Alias *"
NEW_ALIAS_TIP = "The name this app and the command line use for it."
NEW_CLIENT_ID = "Client ID"
NEW_SECRET = "Secret"
NEW_OPTIONAL = "optional"
NEW_WRITES = "Allow writing (vccflow may change this account)"

# Details
SETTING = "Setting"
LEFT = "Left"
RIGHT = "Right"
DETAILS_EMPTY = "Select an item to see its settings in both accounts."
TITLE_TIP = "Click to go to this item in the tree."
# Usage of a data source or a Custom Configuration
USE = {"set": "set", "read": "read", "config": "read"}
USE_NOT_READ = "not read yet"
USE_PROPERTY = "set (property)"
USE_NO_ITEM = "(not in this account)"
USAGE_NO_LISTS = "{}: not read yet: {}."
USE_NO_PLAN = "(no such plan)"
USE_NO_APPLET = "(no such applet)"
USAGE = "Usage"
USAGE_COUNT = "{}: used in {} places, {} of them plans"
COPY = "&Copy"
GO_TO = "&Go to it in the tree"
GO_TIP = "Click to go to it in the tree."
USAGE_PART = "{}: only {} of {} plans read; the usage may be incomplete."
USAGE_NO_PLANS = "{}: the list of plans has not been read."
USAGE_ONE_SIDE = "{} applets use it in one account only"
USAGE_OTHER = "{} applets use it in another way"
USAGE_NONE = "No plan uses it."
USAGE_BUTTON = "Read all plans to see the usage"
DETAILS_READING = "Reading the settings…"
DIFFERENCES = "Differences"
NOTES = "Notes"
SOURCE_TARGET = "Source is {} (left), target is {} (right)."
AUDIO_NOTE = "Audio files are compared by name and size, not by content."
ERROR = "Could not be read"

# Menus
MENU_FILE = "&File"
MENU_VIEW = "&View"
MENU_COMPARE = "&Compare"
MENU_THEME = "&Theme"
EXIT = "E&xit"
THEMES = {"system": "Follow the &system", "light": "&Light", "dark": "&Dark"}
REFRESH = "&Read the selected item again"
READ_USAGE = "Read all &plans (for usage)"
READ_USAGE_TIP = ("Reads every applet of every plan of both accounts, also the plans only one of them has, to show "
                  "where data sources and Custom Configurations are used. About 10 seconds per plan and account.")
COMPARE_ALL = "Compare &everything"
COMPARE_ALL_TIP = "Reads every list and every plan both accounts have. About 10 seconds per plan and account."
STOP = "&Stop reading"
WHERE = "Where"
