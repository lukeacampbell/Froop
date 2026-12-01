import unittest

from description_text import plain_text


class DescriptionTextTests(unittest.TestCase):
    def test_entity_encoded_markup(self):
        self.assertEqual(plain_text("&lt;p&gt;Build &amp;amp; ship&lt;/p&gt;"), "Build & ship")

    def test_hidden_content_is_removed(self):
        self.assertEqual(plain_text("<p>Hello</p><script>bad()</script><style>bad</style><template>hidden</template><p>world</p>"), "Hello world")

    def test_attributes_are_not_visible_text(self):
        self.assertEqual(plain_text('<a href="javascript:bad()" title="hidden">Apply</a>'), "Apply")

    def test_blocks_and_whitespace(self):
        self.assertEqual(plain_text("<div> Software\n Engineer </div><p> Build APIs </p>"), "Software Engineer Build APIs")
