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
F_ALLOW_TRANSFER = "Display in agent interface"  # allowTransfer; as VCC Admin labels them (user, 2026-12-23)
F_ALLOW_SCV_TRANSFER = "Show in Salesforce Omni-Channel flows"
F_DTMF_TRANSFER = "Allow DTMF transfer"
F_NON_VOICE = "External non-voice processing"
F_RESTRICTION = "Interaction plan type"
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

# Copying an Interaction Plan (copy_wizard.py)
COPY_TO = "&Copy to {}…"
COPY_TO_TIP = "Copies this into the other panel's account, asking before it writes."
COPY_NO_OTHER = "Copy to the other account…"
COPY_NO_OTHER_TIP = "Connect an account in the other panel first."
COPY_READ_ONLY = "{} is read-only"
COPY_READ_ONLY_TIP = "vccflow may not write to {}: allow_portal_writes is not set for it in accounts.toml."
COPY_NOT_READ = "Copy to {}: reading its list…"
CW_WINDOW = "Copy '{}' to {}"
CW_TARGET_TITLE = "Target plan"
CW_TARGET_SUB = "Where to copy '{}' from {} in {}."
CW_NEW_PLAN = "New plan '{}'"
CW_PROPERTIES = "Data sources set by the Interaction Plan"
CW_KEEP = "Leave the target's unchanged"
CW_ADD = "Add the source's to the target's (a data source both have gets the source's value)"
CW_APPLY = "Apply the source's: the target keeps only them"
CW_DONT_COPY = "Don't copy them"
CW_COPY = "Copy them"
CW_NO_PROPERTIES = "Neither plan sets data sources."
CW_PROPERTY_COLUMNS = ["Data source", "Source", "Target now", "After the copy"]
CW_CHECK_TITLE = "Checks"
CW_CHECK_SUB = "The source is exported and the copy into '{}' in {} is checked. Nothing is written yet."
CW_CHECKING = "Checking…"
CW_CANNOT = "The plan cannot be copied:\n{}"
CW_APPLETS = "{} applets will be copied."
CW_LEFT_OUT = "Left out (they cannot be copied yet): {}"
CW_DATA_SOURCES = ("Data sources the target account lacks are made to exist by the auxiliary applet "
                   "'zz vccflow Aux Data Sources': {}")
CW_LATER = {"skills": "The target account has no Skill Tagger yet: its skills are checked during the copy.",
            "groups": "The target account has no ACD yet: its groups are checked during the copy."}
CW_NEW_PLAN_NOTE = "'{}' is created with the source's name only: its settings and Outbound CLID are not copied."
CW_NEW_PLAN_SETTINGS_NOTE = "'{}' is created with the source's name and settings; its Outbound CLID is not copied."
CW_SETTINGS = ("Apply the source plan's settings: Description, Reporting Group, Tags, Allow DTMF transfer, Display in "
               "agent interface, Show in Salesforce Omni-Channel flows")
CW_SETTINGS_NEW = CW_SETTINGS + ", Interaction plan type"
CW_SETTINGS_TIP = "The source plan's settings:\n{}"
# As VCC Admin labels them (user, 2026-12-23).
CW_SETTING_NAMES = {"description": "Description", "reportingGroup": "Reporting Group", "tags": "Tags",
                    "enableDtmfTransfer": "Allow DTMF transfer", "allowTransfer": "Display in agent interface",
                    "allowScvTransfer": "Show in Salesforce Omni-Channel flows",
                    "appletRestrictionLevel": "Interaction plan type"}
CW_LOGIN_BUTTON = "Log in to {}…"
CW_LOGGING_IN = "Logging in to {}: a browser window is open for it…"
CW_LOGIN_FAILED = "The login to {} failed: {}"
CW_SUM_SETTINGS = "The source plan's settings are applied: {}"
CW_SUM_NO_SETTINGS = "The target plan's settings are left unchanged."
CW_SF_FIELDS = ("Data Connector '{}': the target's Salesforce lacks {} of its {} fields of {}; it is copied without "
                "them: {}")
CW_SF_EMPTY = "Data Connector '{}' is created empty and not saved: {}. Missing fields: {}"
CW_INITIAL_CHANGES = "The target's initial applet changes from '{}' to '{}'."
CW_INITIAL_NONE = "The source has no initial applet: none is set."
CW_CREATE_COLUMNS = ["Created in the target account", "Used by"]
CW_KINDS = {"skills": "Skills", "groups": "Groups", "schedules": "Schedules"}
CW_ONE = {"skills": "skill", "groups": "group", "schedules": "schedule"}
CW_CONFIRM_ADD = "Add the {} applets to '{}', which already has {} applets"
CW_SUMMARY_TITLE = "Ready to copy"
CW_COPY_BUTTON = "&Copy"
CW_SUM_NEW = "Create the plan '{}' in {}."
CW_SUM_INTO = "Copy into '{}' in {}, which has {} applets now."
CW_SUM_APPLETS = "{} applets from '{}' in {}."
CW_SUM_PROPERTIES = {"keep": "The plan's data sources are left unchanged.",
                     "add": "The source plan's data sources are added to the target's.",
                     "apply": "The source plan's data sources replace the target's.",
                     "new-keep": "The source plan's data sources are not copied.",
                     "new-apply": "The source plan's data sources are copied."}
CW_SUM_CREATE = {"skills": "Skills created: {}", "groups": "Groups created: {}", "schedules": "Schedules created: {}"}
CW_SUM_NOT_CREATED = "The {} {} is not created: {} created empty and not saved."
CW_SUM_COMPARE = "Then both plans are compared."
CW_RUN_TITLE = "Copying"
CW_RUN_SUB = "'{}' into '{}' in {}."
CW_COPYING = "Copying… The wizard can be closed when it has finished."
CW_DONE = "Copied into '{}'. Both plans are the same."
CW_DONE_DIFFERENT = "Copied, with {} differences or problems: see the log."
CW_FAILED = "The copy failed: {}"
CW_CLOSE = "Close"
CW_STEP = "{} (step {} of {})"
CW_CLICK_TO_COPY = "Click to copy this text."
CW_COPIED = "Copied to the clipboard."
MENU_EDIT = "&Edit"
COPY_RIGHT = "Copy to the &right{}"
COPY_LEFT = "Copy to the &left{}"
COPY_NO_PLAN = "nothing of {} to copy selected"
# Copying a skill, group or schedule (user, 2026-12-23).
IC_ONE = {"skills": "skill", "groups": "group", "schedules": "schedule"}
IC_WINDOW = "Copy the {} '{}' to {}"
IC_FROM = "The {} '{}' from {} into {}."
IC_WHAT = "What is written"
IC_APPLIED = "Newly applied"
IC_REMOVED = "Removed from the target"
IC_WARNINGS = "Warnings"
IC_UPDATE_THAT = "Update the target's group '{}' ({}) with the source's name and maximum times"
IC_AUTO_ID = "Create a new group, with an ID VCC chooses"
IC_OWN_ID = "Create a new group, with this ID:"
IC_OWN_ID_HINT = "The new group's ID"
IC_ENTER_ID = "Enter the new group's ID."
IC_ID_USED = "The ID {} is used in the target too."
IC_COPY = "&Copy"
IC_REPLACE = "&Replace"
IC_DONE_TITLE = "Copied"
IC_FAILED_TITLE = "The copy failed"
IC_READING = "Reading {} of {}…"
COPY_EXISTS = "{} already has it"
COPY_EXISTS_TIP = "A skill the target already has is not copied."
