from handlers.croma import CromaHandler
from handlers.reliance import RelianceHandler
from handlers.zepto import ZeptoHandler

# To add a new company: import it here. That's it.
HANDLERS = [
    CromaHandler(),
    RelianceHandler(),
    ZeptoHandler()
]