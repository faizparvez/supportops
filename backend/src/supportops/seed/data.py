"""The sample data itself: two fictional tenants, with dates as offsets from the seed time (R24)."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from importlib import resources
from uuid import NAMESPACE_DNS, UUID, uuid5

from supportops.demo.constants import DEMO_ADMIN_EMAIL, SAMPLE_CUSTOMER_EMAIL, VELOURA_SLUG

# Fixed IDs: running the seeder again finds the same rows instead of adding new ones (R25).
NAMESPACE = uuid5(NAMESPACE_DNS, "seed.supportops.example")


@dataclass(frozen=True)
class Product:
    sku: str
    name: str
    price_cents: int
    final_sale: bool = False


@dataclass(frozen=True)
class Line:
    """One order line: what, which size, how many."""

    product: Product
    size: str | None = None
    qty: int = 1


@dataclass(frozen=True)
class OrderTemplate:
    """An order whose dates are still "N days ago"."""

    order_number: str
    status: str
    placed_days_ago: int
    delivered_days_ago: int | None
    lines: tuple[Line, ...]


@dataclass(frozen=True)
class SampleItem:
    sku: str
    name: str
    size: str | None
    qty: int
    price_cents: int
    final_sale: bool


@dataclass(frozen=True)
class SampleOrder:
    """An order with real dates, ready to insert."""

    order_number: str
    status: str
    placed_at: datetime
    delivered_at: datetime | None
    total_cents: int
    items: tuple[SampleItem, ...]


@dataclass(frozen=True)
class SampleUser:
    email: str
    role: str
    is_demo: bool = False
    can_upload: bool = False
    # True: the seeder gives this user SEED_ADMIN_PASSWORD. Everyone else can't use password login.
    has_password: bool = False
    order_templates: tuple[OrderTemplate, ...] = ()

    def orders(self, now: datetime) -> list[SampleOrder]:
        """This user's orders as seen at `now`, so "delivered 5 days ago" is always true."""
        return [_dated(template, now) for template in self.order_templates]


@dataclass(frozen=True)
class SeedDocument:
    """A Markdown file shipped in `seed/documents/<tenant slug>/`, seeded like an upload (R32)."""

    key: str
    filename: str
    title: str


@dataclass(frozen=True)
class SampleTenant:
    slug: str
    name: str
    users: tuple[SampleUser, ...]
    documents: tuple[SeedDocument, ...] = ()
    # Shown as buttons in an empty chat; each is answered by one of the tenant's documents.
    starter_questions: tuple[str, ...] = ()
    # Offered with "Talk to a person" when the assistant can't answer (R36).
    support_contact: str = ""

    @property
    def id(self) -> UUID:
        return uuid5(NAMESPACE, self.slug)

    def user_id(self, user: SampleUser) -> UUID:
        return uuid5(NAMESPACE, f"{self.slug}/{user.email}")

    def document_id(self, document: SeedDocument) -> UUID:
        return uuid5(NAMESPACE, f"{self.slug}/documents/{document.key}")

    def document_bytes(self, document: SeedDocument) -> bytes:
        """Read through importlib.resources, so it works from an installed package or image."""
        folder = resources.files("supportops.seed").joinpath("documents", self.slug)
        return folder.joinpath(document.filename).read_bytes()


def _dated(template: OrderTemplate, now: datetime) -> SampleOrder:
    delivered = template.delivered_days_ago
    return SampleOrder(
        order_number=template.order_number,
        status=template.status,
        # Two hours earlier, so an order placed "0 days ago" isn't placed at this very second.
        placed_at=now - timedelta(days=template.placed_days_ago, hours=2),
        delivered_at=None if delivered is None else now - timedelta(days=delivered),
        total_cents=sum(line.qty * line.product.price_cents for line in template.lines),
        items=tuple(
            SampleItem(
                sku=line.product.sku,
                name=line.product.name,
                size=line.size,
                qty=line.qty,
                price_cents=line.product.price_cents,
                final_sale=line.product.final_sale,
            )
            for line in template.lines
        ),
    )


# ---------- Veloura Outfitters ----------

RUNNER = Product("VEL-SNK-RUN", "Meridian Runner Sneaker", 11900)
COURT = Product("VEL-SNK-CRT", "Courtside Leather Sneaker", 13500)
CANVAS = Product("VEL-SNK-CNV", "Harbor Canvas Sneaker", 6900)
TEE = Product("VEL-TOP-TEE", "Everyday Cotton Tee", 2800)
OXFORD = Product("VEL-TOP-OXF", "Brushed Oxford Shirt", 6400)
HOODIE = Product("VEL-TOP-HOD", "Fleece Pullover Hoodie", 7200)
CHINO = Product("VEL-BTM-CHN", "Tapered Stretch Chino", 7800)
DENIM = Product("VEL-BTM-DNM", "Straight Selvedge Jean", 9800)
JACKET = Product("VEL-OUT-RNJ", "Packable Rain Jacket", 14500)
SOCKS = Product("VEL-ACC-SOX", "Merino Crew Socks, 3 pack", 2400)
BEANIE = Product("VEL-ACC-BNE", "Ribbed Wool Beanie", 2900)
SALE_TEE = Product("VEL-SLE-TEE", "Last Season Graphic Tee", 1200, final_sale=True)
SALE_SANDAL = Product("VEL-SLE-SND", "Clearance Trail Sandal", 3500, final_sale=True)

# Oldest first. The refund window is 30 days from delivery: VO-10015 is just outside it and
# VO-10016 just inside. VO-10023 is the one the demo script asks about and then refunds (M4, M5).
VELOURA_ORDERS = (
    OrderTemplate("VO-10001", "delivered", 118, 113, (Line(RUNNER, "42"), Line(SOCKS, "M"))),
    OrderTemplate("VO-10002", "delivered", 109, 104, (Line(TEE, "M", 3),)),
    OrderTemplate("VO-10003", "returned", 101, 96, (Line(COURT, "41"),)),
    OrderTemplate("VO-10004", "delivered", 93, 88, (Line(DENIM, "32"), Line(OXFORD, "M"))),
    OrderTemplate("VO-10005", "cancelled", 88, None, (Line(JACKET, "L"),)),
    OrderTemplate("VO-10006", "delivered", 81, 76, (Line(BEANIE), Line(SOCKS, "M", 2))),
    OrderTemplate("VO-10007", "delivered", 75, 70, (Line(CANVAS, "42"),)),
    OrderTemplate("VO-10008", "delivered", 70, 65, (Line(HOODIE, "M"), Line(TEE, "M"))),
    OrderTemplate("VO-10009", "returned", 64, 59, (Line(CHINO, "31"),)),
    OrderTemplate("VO-10010", "delivered", 58, 53, (Line(CHINO, "32"),)),
    OrderTemplate("VO-10011", "delivered", 52, 47, (Line(SALE_TEE, "M", 2),)),
    OrderTemplate("VO-10012", "cancelled", 49, None, (Line(RUNNER, "43"),)),
    OrderTemplate("VO-10013", "delivered", 45, 40, (Line(JACKET, "M"),)),
    OrderTemplate("VO-10014", "delivered", 39, 34, (Line(OXFORD, "M", 2),)),
    OrderTemplate("VO-10015", "delivered", 35, 31, (Line(COURT, "42"),)),
    OrderTemplate("VO-10016", "delivered", 32, 28, (Line(DENIM, "32"),)),
    OrderTemplate("VO-10017", "delivered", 28, 24, (Line(TEE, "L", 2), Line(BEANIE))),
    OrderTemplate("VO-10018", "returned", 26, 21, (Line(HOODIE, "L"),)),
    OrderTemplate("VO-10019", "delivered", 22, 18, (Line(SOCKS, "M", 4),)),
    OrderTemplate("VO-10020", "delivered", 18, 14, (Line(SALE_SANDAL, "42"),)),
    OrderTemplate("VO-10021", "delivered", 15, 11, (Line(CHINO, "32"), Line(OXFORD, "M"))),
    OrderTemplate("VO-10022", "delivered", 12, 8, (Line(CANVAS, "42"),)),
    OrderTemplate("VO-10023", "delivered", 9, 5, (Line(RUNNER, "42"),)),
    OrderTemplate("VO-10024", "delivered", 7, 3, (Line(HOODIE, "M"), Line(SALE_TEE, "M"))),
    OrderTemplate("VO-10025", "cancelled", 6, None, (Line(DENIM, "33"),)),
    OrderTemplate("VO-10026", "shipped", 5, None, (Line(JACKET, "M"),)),
    OrderTemplate("VO-10027", "shipped", 4, None, (Line(COURT, "42"), Line(SOCKS, "M"))),
    OrderTemplate("VO-10028", "shipped", 3, None, (Line(TEE, "M", 2), Line(CHINO, "32"))),
    OrderTemplate("VO-10029", "processing", 1, None, (Line(RUNNER, "42"),)),
    OrderTemplate("VO-10030", "processing", 0, None, (Line(OXFORD, "M"), Line(BEANIE))),
)

VELOURA = SampleTenant(
    slug=VELOURA_SLUG,
    name="Veloura Outfitters",
    users=(
        SampleUser(SAMPLE_CUSTOMER_EMAIL, "customer", order_templates=VELOURA_ORDERS),
        SampleUser(DEMO_ADMIN_EMAIL, "admin", is_demo=True),
        SampleUser("admin@veloura.example", "admin", can_upload=True, has_password=True),
    ),
    documents=(
        SeedDocument("returns-and-refunds", "returns-and-refunds.md", "Returns and refunds"),
        SeedDocument("shipping", "shipping.md", "Shipping and delivery"),
        SeedDocument("sizing-guide", "sizing-guide.md", "Sizing guide"),
        SeedDocument("faq", "faq.md", "Frequently asked questions"),
        SeedDocument("care-guide", "care-guide.md", "Care guide"),
    ),
    starter_questions=(
        "How long do I have to return an item?",
        "Can I get a refund on a final-sale item?",
        "How long does standard delivery take?",
        "Does the Courtside Leather sneaker run small?",
    ),
    support_contact="help@veloura.example",
)

# ---------- Planloom, a project-management app ----------
# Exists only to prove that the two tenants can't see each other.

TEAM_PLAN = Product("PLM-TEAM-YR", "Planloom Team plan, 1 year", 24000)
SEAT_PACK = Product("PLM-SEAT-5", "Extra seats, pack of 5", 6000)

PLANLOOM = SampleTenant(
    slug="planloom",
    name="Planloom",
    users=(
        SampleUser("admin@planloom.example", "admin"),
        SampleUser(
            "rowan.ellery@customer.example",
            "customer",
            order_templates=(
                OrderTemplate("PL-2001", "delivered", 60, 60, (Line(TEAM_PLAN),)),
                OrderTemplate("PL-2003", "processing", 1, None, (Line(SEAT_PACK, qty=2),)),
            ),
        ),
        SampleUser(
            "imani.castell@customer.example",
            "customer",
            order_templates=(OrderTemplate("PL-2002", "delivered", 12, 12, (Line(TEAM_PLAN),)),),
        ),
    ),
    documents=(SeedDocument("getting-started", "getting-started.md", "Getting started"),),
    starter_questions=(
        "How do I create my first board?",
        "How do I invite my team?",
        "How does Planloom bill the Team plan?",
    ),
    support_contact="support@planloom.example",
)

TENANTS = (VELOURA, PLANLOOM)
