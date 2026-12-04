"""Tests for the shared Bootstrap pagination controls."""

from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.test import SimpleTestCase

from core.views import _page_numbers


class PaginationTemplateTests(SimpleTestCase):
    def _render(self, number, total=120):
        page_obj = Paginator(range(total), 20).get_page(number)
        return render_to_string('core/_pagination.html', {
            'page_obj': page_obj,
            'page_numbers': _page_numbers(page_obj),
        })

    def test_a_middle_page_links_to_first_previous_next_and_last(self):
        html = self._render(3)

        self.assertIn('href="?page=1" aria-label="First page"', html)
        self.assertIn('href="?page=2" aria-label="Previous page"', html)
        self.assertIn('href="?page=4" aria-label="Next page"', html)
        self.assertIn('href="?page=6" aria-label="Last page"', html)
        self.assertIn('aria-current="page">3</span>', html)

    def test_a_middle_page_shows_five_pages_with_ellipses(self):
        html = self._render(6, total=220)

        for number in (4, 5, 7, 8):
            self.assertIn(f'href="?page={number}"', html)
        self.assertIn('aria-current="page">6</span>', html)
        self.assertEqual(html.count('…'), 2)
        self.assertNotIn('pagination-sm', html)
        self.assertNotIn('Page 6 of 11', html)

    def test_the_first_page_disables_first_and_previous(self):
        html = self._render(1)

        self.assertNotIn('href="?page=0"', html)
        self.assertNotIn('aria-label="First page"', html)
        self.assertNotIn('aria-label="Previous page"', html)
        self.assertIn('href="?page=2"', html)

    def test_the_last_page_disables_next_and_last(self):
        html = self._render(6)

        self.assertNotIn('href="?page=7"', html)
        self.assertNotIn('aria-label="Next page"', html)
        self.assertNotIn('aria-label="Last page"', html)
        self.assertIn('href="?page=5"', html)

    def test_a_single_page_renders_nothing(self):
        self.assertEqual(self._render(1, total=20).strip(), '')
