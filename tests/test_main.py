import csv
import io

import pytest
from django.urls import reverse
from django_scopes import scope, scopes_disabled

from pretalx.common.models.exports import TableExport
from pretalx.common.tables.export import get_exportable_tables, render_export
from pretalx.event.domain.plugins import disable_plugin
from pretalx.person.enums import EmailVerificationState
from pretalx.person.models import User

from pretalx_pages.models import Page
from pretalx_pages.signals import (
    event_copy_data_receiver,
    footer_link_pages,
    pretalx_activitylog_display,
    pretalx_activitylog_object_link,
    show_pages_to_orgnisers,
)
from pretalx_pages.tables import PageTable


@pytest.mark.django_db
def test_orga_can_list_pages(orga_client, event):
    response = orga_client.get(
        reverse("plugins:pretalx_pages:index", kwargs={"event": event.slug})
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_orga_can_list_pages_with_pages(orga_client, event, page):
    response = orga_client.get(
        reverse("plugins:pretalx_pages:index", kwargs={"event": event.slug})
    )
    assert response.status_code == 200
    assert page.title in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("user_kind", ("anonymous", "no_access", "reviewer"))
@pytest.mark.parametrize(
    ("url_name", "method", "with_page"),
    (
        ("index", "get", False),
        ("create", "get", False),
        ("edit", "get", True),
        ("delete", "post", True),
    ),
)
def test_orga_views_reject_unauthorised(
    client, event, page, review_user, user_kind, url_name, method, with_page
):
    if user_kind == "reviewer":
        client.force_login(review_user)
    elif user_kind == "no_access":
        client.force_login(
            User.objects.create_user(
                email="nobody@example.org",
                password="nobodypw1!",
                email_verification_state=EmailVerificationState.VERIFIED,
            )
        )
    kwargs = {"event": event.slug}
    if with_page:
        kwargs["page"] = page.slug
    response = getattr(client, method)(
        reverse(f"plugins:pretalx_pages:{url_name}", kwargs=kwargs)
    )
    if user_kind == "anonymous":
        assert response.status_code == 302
        assert "/login/" in response.url
    else:
        assert response.status_code == 404
    with scopes_disabled():
        assert Page.objects.filter(pk=page.pk).exists()


@pytest.mark.django_db
def test_orga_can_create_page(orga_client, event):
    response = orga_client.get(
        reverse("plugins:pretalx_pages:create", kwargs={"event": event.slug})
    )
    assert response.status_code == 200

    response = orga_client.post(
        reverse("plugins:pretalx_pages:create", kwargs={"event": event.slug}),
        {
            "title_0": "New Page",
            "slug": "new-page",
            "text_0": "Content here",
            "link_in_footer": "on",
        },
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        assert Page.objects.filter(event=event, slug="new-page").exists()
        p = Page.objects.get(event=event, slug="new-page")
        assert p.link_in_footer is True
        assert p.position == 1


@pytest.mark.django_db
def test_orga_can_edit_page(orga_client, event, page):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:edit",
            kwargs={"event": event.slug, "page": page.slug},
        )
    )
    assert response.status_code == 200

    response = orga_client.post(
        reverse(
            "plugins:pretalx_pages:edit",
            kwargs={"event": event.slug, "page": page.slug},
        ),
        {
            "title_0": "Updated Title",
            "slug": page.slug,
            "text_0": "Updated content",
            "link_in_footer": "",
        },
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        page.refresh_from_db()
        assert str(page.title) == "Updated Title"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("next_url", "follows_next"),
    (
        (None, False),
        ("/orga/event/{slug}/pages/?page=2", True),
        ("https://evil.example.com/", False),
    ),
)
def test_orga_can_delete_page(orga_client, event, page, next_url, follows_next):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:delete",
            kwargs={"event": event.slug, "page": page.slug},
        )
    )
    assert response.status_code == 200
    if next_url:
        next_url = next_url.format(slug=event.slug)

    response = orga_client.post(
        reverse(
            "plugins:pretalx_pages:delete",
            kwargs={"event": event.slug, "page": page.slug},
        ),
        query_params={"next": next_url} if next_url else None,
    )
    assert response.status_code == 302
    assert response.url == (
        next_url
        if follows_next
        else reverse("plugins:pretalx_pages:index", kwargs={"event": event.slug})
    )
    with scopes_disabled():
        assert not Page.objects.filter(event=event, slug="test-page").exists()


@pytest.mark.django_db
def test_page_move_up(orga_client, event, page, footer_page):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:up",
            kwargs={"event": event.slug, "page": footer_page.slug},
        ),
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        footer_page.refresh_from_db()
        page.refresh_from_db()
        assert footer_page.position < page.position


@pytest.mark.django_db
def test_page_move_down(orga_client, event, page, footer_page):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:down",
            kwargs={"event": event.slug, "page": page.slug},
        ),
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        page.refresh_from_db()
        footer_page.refresh_from_db()
        assert page.position > footer_page.position


@pytest.mark.django_db
def test_page_move_up_first_stays(orga_client, event, page, footer_page):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:up", kwargs={"event": event.slug, "page": page.slug}
        ),
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        page.refresh_from_db()
        assert page.position == 0


@pytest.mark.django_db
def test_page_move_down_last_stays(orga_client, event, page, footer_page):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:down",
            kwargs={"event": event.slug, "page": footer_page.slug},
        ),
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        footer_page.refresh_from_db()
        assert footer_page.position == 1


@pytest.mark.django_db
def test_reviewer_cannot_move_pages(review_client, event, page):
    response = review_client.get(
        reverse(
            "plugins:pretalx_pages:up", kwargs={"event": event.slug, "page": page.slug}
        )
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_move_nonexistent_page_404(orga_client, event):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:up",
            kwargs={"event": event.slug, "page": "nonexistent"},
        )
    )
    assert response.status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("order", "expected_positions"), (("footer,page", (1, 0)), ("", (0, 1)))
)
def test_page_list_reorder(
    orga_client, event, page, footer_page, order, expected_positions
):
    pks = {"page": page.pk, "footer": footer_page.pk}
    data = {"order": ",".join(str(pks[key]) for key in order.split(",") if key)}
    response = orga_client.post(
        reverse("plugins:pretalx_pages:index", kwargs={"event": event.slug}), data
    )
    assert response.status_code == 200
    with scopes_disabled():
        page.refresh_from_db()
        footer_page.refresh_from_db()
    assert (page.position, footer_page.position) == expected_positions


@pytest.mark.django_db
def test_page_list_reorder_foreign_page_404(orga_client, event, other_event, page):
    with scopes_disabled():
        foreign = Page.objects.create(
            event=other_event, title="Foreign", slug="foreign", text="x"
        )
    response = orga_client.post(
        reverse("plugins:pretalx_pages:index", kwargs={"event": event.slug}),
        {"order": f"{foreign.pk},{page.pk}"},
    )
    assert response.status_code == 404
    with scopes_disabled():
        page.refresh_from_db()
    assert page.position == 0


@pytest.mark.django_db
def test_public_page_view(client, event, page):
    response = client.get(
        reverse(
            "plugins:pretalx_pages:show",
            kwargs={"event": event.slug, "slug": page.slug},
        )
    )
    assert response.status_code == 200
    assert "Test Page" in response.content.decode()
    assert "<strong>test</strong>" in response.content.decode()


@pytest.mark.django_db
def test_public_page_view_non_public_event(client, orga_user, event, page):
    event.is_public = False
    event.save()
    url = reverse(
        "plugins:pretalx_pages:show", kwargs={"event": event.slug, "slug": page.slug}
    )

    assert client.get(url).status_code == 404

    client.force_login(orga_user)
    assert client.get(url).status_code == 200


@pytest.mark.django_db
def test_public_page_view_fediverse_handle(client, event):
    with scopes_disabled():
        Page.objects.create(
            event=event,
            slug="fedi-page",
            position=0,
            title="Fedi Page",
            text="Follow @pretalxdemo@chaos.social for news.",
        )
    response = client.get(
        reverse(
            "plugins:pretalx_pages:show",
            kwargs={"event": event.slug, "slug": "fedi-page"},
        )
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert ">@pretalxdemo@chaos.social</a>" in content
    assert "mailto:pretalxdemo@chaos.social" not in content


@pytest.mark.django_db
def test_public_page_view_nonexistent(client, event):
    response = client.get(
        reverse(
            "plugins:pretalx_pages:show", kwargs={"event": event.slug, "slug": "nope"}
        )
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_public_page_view_case_insensitive(client, event, page):
    response = client.get(
        reverse(
            "plugins:pretalx_pages:show",
            kwargs={"event": event.slug, "slug": "Test-Page"},
        )
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_footer_links(event, footer_page, page):
    class FakeRequest:
        pass

    with scope(event=event):
        result = footer_link_pages(sender=event, request=FakeRequest())
    assert len(result) == 1
    assert result[0]["label"] == footer_page.title


@pytest.mark.django_db
def test_event_copy(event, other_event, page, footer_page):
    with scopes_disabled():
        event_copy_data_receiver(sender=other_event, other=event.slug)
        assert Page.objects.filter(event=other_event).count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("action", "expected"),
    (
        ("pretalx_pages.page.added", "The page has been created."),
        ("pretalx_pages.page.changed", "The page has been modified."),
        ("pretalx_pages.page.deleted", "The page has been deleted."),
        ("some.other.action", None),
    ),
)
def test_activitylog_display(event, action, expected):
    class FakeLog:
        action_type = action

    result = pretalx_activitylog_display(sender=event, activitylog=FakeLog())
    if expected:
        assert str(result) == expected
    else:
        assert result is None


@pytest.mark.django_db
def test_activitylog_object_link(event, page):
    class FakeLog:
        content_object = page

    result = pretalx_activitylog_object_link(sender=event, activitylog=FakeLog())
    assert "Test Page" in result
    assert page.slug in result


@pytest.mark.django_db
def test_activitylog_object_link_wrong_type(event):
    class FakeLog:
        content_object = event

    result = pretalx_activitylog_object_link(sender=event, activitylog=FakeLog())
    assert result is None


@pytest.mark.django_db
def test_nav_event_signal(orga_client, orga_user, event):
    class FakeRequest:
        user = orga_user
        path = f"/orga/event/{event.slug}/pages/"

    FakeRequest.event = event
    result = show_pages_to_orgnisers(sender=event, request=FakeRequest())
    assert len(result) == 1
    assert result[0]["label"] == "Pages"
    assert result[0]["active"] is True


@pytest.mark.django_db
def test_nav_event_signal_reviewer(review_user, event):
    class FakeRequest:
        user = review_user
        path = f"/orga/event/{event.slug}/pages/"

    FakeRequest.event = event
    result = show_pages_to_orgnisers(sender=event, request=FakeRequest())
    assert result == []


@pytest.mark.django_db
def test_page_ordering(event):
    with scopes_disabled():
        p1 = Page.objects.create(
            event=event, slug="z-page", position=0, title="Z", text="Z"
        )
        p2 = Page.objects.create(
            event=event, slug="a-page", position=0, title="A", text="A"
        )
        pages = list(Page.objects.filter(event=event))
    assert pages[0] == p2
    assert pages[1] == p1


@pytest.mark.django_db
def test_create_page_duplicate_slug(orga_client, event, page):
    response = orga_client.post(
        reverse("plugins:pretalx_pages:create", kwargs={"event": event.slug}),
        {
            "title_0": "Dup",
            "slug": page.slug,
            "text_0": "Duplicate slug",
            "link_in_footer": "",
        },
    )
    assert response.status_code == 200
    with scopes_disabled():
        assert Page.objects.filter(event=event).count() == 1


@pytest.mark.django_db
def test_edit_nonexistent_page_404(orga_client, event):
    response = orga_client.get(
        reverse(
            "plugins:pretalx_pages:edit",
            kwargs={"event": event.slug, "page": "nonexistent"},
        )
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_delete_nonexistent_page_404(orga_client, event):
    response = orga_client.post(
        reverse(
            "plugins:pretalx_pages:delete",
            kwargs={"event": event.slug, "page": "nonexistent"},
        )
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_edit_page_without_changes(orga_client, event, page):
    response = orga_client.post(
        reverse(
            "plugins:pretalx_pages:edit",
            kwargs={"event": event.slug, "page": page.slug},
        ),
        {
            "title_0": "Test Page",
            "slug": page.slug,
            "text_0": "This is a **test** page.",
            "link_in_footer": "",
        },
        follow=True,
    )
    assert response.status_code == 200
    with scopes_disabled():
        assert (
            not page.logged_actions()
            .filter(action_type="pretalx_pages.page.changed")
            .exists()
        )


@pytest.mark.django_db
def test_edit_page_invalid(orga_client, event, page):
    response = orga_client.post(
        reverse(
            "plugins:pretalx_pages:edit",
            kwargs={"event": event.slug, "page": page.slug},
        ),
        {"title_0": "", "slug": page.slug, "text_0": "", "link_in_footer": ""},
    )
    assert response.status_code == 200
    with scopes_disabled():
        page.refresh_from_db()
        assert str(page.title) == "Test Page"


@pytest.mark.django_db
def test_create_page_invalid_slug(orga_client, event):
    response = orga_client.post(
        reverse("plugins:pretalx_pages:create", kwargs={"event": event.slug}),
        {"title_0": "Bad", "slug": "!!!bad!!!", "text_0": "Invalid slug"},
    )
    assert response.status_code == 200
    with scopes_disabled():
        assert Page.objects.filter(event=event).count() == 0


@pytest.mark.django_db
def test_page_table_exportable_only_with_plugin_enabled(event):
    assert get_exportable_tables(event)["PageTable"] is PageTable

    with scopes_disabled():
        disable_plugin(event, "pretalx_pages")

    assert "PageTable" not in get_exportable_tables(event)


@pytest.mark.django_db
def test_page_export_renders_csv(event, orga_user, page, footer_page):
    output = io.BytesIO()
    with scope(event=event):
        render_export(
            event,
            orga_user,
            {
                "table": "PageTable",
                "columns": ["title", "slug", "position", "link_in_footer", "text"],
                "ordering": [],
                "filters": {},
                "serializer": "csv",
                "serializer_options": {},
            },
            output,
        )

    rows = list(csv.reader(io.StringIO(output.getvalue().decode("utf-8-sig"))))
    assert rows == [
        [
            "ID",
            "Page title",
            "URL to static page",
            "Position",
            "Show link in the event footer",
            "Page content",
        ],
        [str(page.pk), "Test Page", "test-page", "0", "No", "This is a **test** page."],
        [
            str(footer_page.pk),
            "Footer Page",
            "footer-page",
            "1",
            "Yes",
            "This page shows in the footer.",
        ],
    ]


@pytest.mark.django_db
def test_page_export_view_data_redirects_to_page_list(orga_client, event, page):
    with scopes_disabled():
        export = TableExport.objects.create(
            event=event,
            name="Footer pages",
            table="PageTable",
            ordering=["-slug"],
            serializer="csv",
        )

    response = orga_client.get(export.view_data_url, follow=True)

    assert response.redirect_chain == [
        (
            reverse("plugins:pretalx_pages:index", kwargs={"event": event.slug})
            + "?sort=-slug",
            302,
        )
    ]
    assert list(response.context["table"].data.data) == [page]
