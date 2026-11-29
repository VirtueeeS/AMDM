from dataclasses import dataclass

from creart import it

from src.config import Config


@dataclass
class Flags:
    force_save: bool = False
    include_participate_in_works: bool = False
    language: str = it(Config).region.language
    # auto: use config auto routing; off: disable display mapping; region code: force metadata storefront.
    meta_storefront: str = "auto"
