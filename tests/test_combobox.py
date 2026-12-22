"""Offline Apply tests using synthetic HTML only."""
import json
import subprocess
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from test_stage5 import Page

from backend.app import filler

try:
    from playwright.async_api import Error as PlaywrightError, async_playwright
except ModuleNotFoundError:
    async_playwright = None


FIXTURE = """
<form>
<label>School<input role="combobox" aria-expanded="false" id="school"></label>
<label>Degree<input aria-autocomplete="list" id="degree"></label>
<label>Are you authorized to work in the US?<input aria-controls="auth-list" id="auth"></label>
<label>Will you require sponsorship?<input role="combobox" id="visa"></label>
<label>Gender<input role="combobox" id="gender"></label>
<label>School<input role="combobox" id="honeypot"></label>
<label>Gender<input role="combobox" aria-label="School" id="conflict"></label>
<button>Submit</button>
</form>
<div role="listbox"><div role="option">Example College</div></div>
<script>
window.events = {typed:[], clicks:[], submits:0, keys:[]};
document.addEventListener('submit', e => { events.submits++; e.preventDefault() });
document.addEventListener('keydown', e => events.keys.push(e.key));
document.addEventListener('click', e => events.clicks.push(e.target.id));
window.choices = {school:['Example College West', ' EXAMPLE   college '],
 degree:['Bachelor of Arts','Bachelor of Science'], auth:['No','YES'],
 visa:['Yes','No'], gender:['Prefer not to say']};
document.addEventListener('input', e => {
 const field = e.target, id = field.id, listId = id + '-list';
 document.getElementById(listId)?.remove();
 if (!field.value) return;
 events.typed.push(id);
 setTimeout(() => {
   if (!field.value) return;
   const list = document.createElement('div');
   list.role = 'listbox';
   list.id = listId;
   field.setAttribute('aria-expanded','true');
   field.setAttribute('aria-controls',listId);
   (choices[id] || []).forEach((text, i) => {
     const option = document.createElement(window.tag || 'div');
     option.role = 'option';
     option.id = id + i;
     option.textContent = text;
     option.onclick = () => { field.value = ''; list.remove() };
     list.append(option);
   });
   document.querySelector('form').append(list);
 }, 75);
});
</script>
"""


@unittest.skipUnless(async_playwright, "Playwright unavailable")
class ComboTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        driver = await async_playwright().start()
        self.addAsyncCleanup(driver.stop)
        try:
            browser = await driver.chromium.launch()
        except PlaywrightError as exc:
            if "Executable doesn't exist" in str(exc):
                self.skipTest("Playwright Chromium unavailable")
            raise
        self.addAsyncCleanup(browser.close)
        self.page = await browser.new_page(offline=True)
        await self.page.set_content(FIXTURE)

    async def test_exact_and_consent(self):
        result = await filler.fill(self.page, dict(school="Example College", degree="Bachelor of Science",
                                                   work_authorization="Yes", sponsorship_needed="No"))
        self.assertEqual(len(result["entered"]), 4)
        self.assertEqual(await self.page.evaluate("events"), dict(
            typed=["school", "degree", "auth", "visa"], clicks=["school1", "degree1", "auth1", "visa1"],
            submits=0, keys=[]))
        await self.page.evaluate("events.typed = []")
        await filler.fill(self.page, {"gender": "Prefer not to say"})
        self.assertEqual(await self.page.evaluate("events.typed"), ["gender"])
        self.assertEqual(await self.page.evaluate("events.clicks.at(-1)"), "gender0")

    async def test_mismatch_duplicate_and_button(self):
        await self.page.evaluate("choices.auth = ['Yes','YES']")
        result = await filler.fill(self.page, dict(school="Example", degree="Bachelors Degree",
                                                   work_authorization="Yes"))
        self.assertFalse(result["entered"])
        self.assertIn("School", result["unanswered"])
        await self.page.evaluate("window.tag = 'button'")
        await filler.fill(self.page, dict(sponsorship_needed="No"))
        self.assertTrue(await self.page.evaluate("[...document.querySelectorAll('input')].every(i => !i.value)"))
        self.assertEqual(await self.page.evaluate("events"), dict(
            typed=["school", "degree", "auth", "visa"], clicks=[], submits=0, keys=[]))

    async def test_interrupted(self):
        await self.page.evaluate("""document.addEventListener('input', () => {
          location.hash = 'changed';
        })""")
        with self.assertRaises(ValueError):
            await filler.fill(self.page, dict(school="Example College"))
        self.assertEqual(await self.page.evaluate("events.clicks"), [])


class OfflineTests(unittest.IsolatedAsyncioTestCase):
    def test_option_filter(self):
        # Exercise the production JS without a browser dependency.
        script = "const find = " + filler.EXACT_OPTION + r""";
        const el = {isConnected:true, value:'Example College',
                    getAttribute:key => key === 'aria-controls' ? 'schools' : 'true'};
        const list = {matches:s => s === '[role=listbox]', querySelectorAll:() => options};
        const document = {getElementById:id => id === 'schools' ? list : null};
        const node = innerText => ({innerText, matches:() => true, checkVisibility:() => true,
            closest:s => s === '[role=listbox]' ? list : null, getClientRects:() => [1],
            querySelector:() => null});
        const options = [node('Example College West'), node(' EXAMPLE   College ')];
        const index = () => options.indexOf(find(el, el.value));
        const results = [index()];
        options.push(node('Example College'));
        results.push(index());
        options[1].checkVisibility = () => false;
        results.push(index());
        options[2].matches = () => false;
        results.push(index());
        options.pop();
        results.push(index());
        console.log(JSON.stringify(results));
        """
        self.assertEqual(json.loads(subprocess.check_output(["node", "-e", script])), [1, -1, 2, -1, -1])

    async def test_filtered_controls_and_cleanup(self):
        page = Page("""<form><input name="school"/><input name="degree"/>
          <input name="work_authorization"/><input name="sponsorship_needed"/>
          <input name="gender"/><input name="email"/>
          <input name="trap" aria-label="School"/><input name="phone" aria-label="School"/>
          <input name="veteran_status"/></form>""")
        for control in page.controls:
            control.data["combo"] = True
            control.evaluate = AsyncMock(return_value=control.data)
            handle = MagicMock(dispose=AsyncMock())
            handle.as_element.return_value = AsyncMock()
            control.evaluate_handle = AsyncMock(return_value=handle)
        last = page.controls[-1]
        last.evaluate_handle.return_value.as_element.return_value = None
        with patch.object(filler.asyncio, "sleep", new_callable=AsyncMock):
            result = await filler.fill(page, dict(school="Example College", degree="Bachelor of Science",
                work_authorization="Yes", sponsorship_needed="No", gender="Woman", veteran_status="Unknown"))
        self.assertEqual([c.value for c in page.controls], [
            "Example College", "Bachelor of Science", "Yes", "No", "Woman", None, None, None, "Unknown"])
        self.assertEqual(len(result["entered"]), 5)
        for control in page.controls[:5]:
            control.evaluate_handle.return_value.as_element.return_value.click.assert_awaited_once()
        self.assertIn("veteran_status", result["unanswered"])
        self.assertIn("dispatchEvent", last.evaluate.await_args.args[0])
        self.assertEqual(last.evaluate.await_args.args[1], "Unknown")

    async def test_stop_during_lookup(self):
        for reason in ("blocked", "url", "captcha"):
            page = Page('<form><input name="school"/></form>')
            control = page.controls[0]
            control.data["combo"] = True
            control.evaluate_handle = AsyncMock()

            async def interrupt(value):
                if reason == "url":
                    page.url += "#changed"
                page.captcha = reason == "captcha"

            control.fill = AsyncMock(side_effect=interrupt)
            if reason == "captcha":
                result = await filler.fill(page, {"school": "Example"})
                self.assertTrue(result["captcha"])
            else:
                with self.assertRaises(ValueError):
                    await filler.fill(page, {"school": "Example"},
                                      blocked=lambda: reason == "blocked" and control.fill.await_count)
            control.evaluate_handle.assert_not_awaited()

    async def test_custom_questions(self):
        page = Page("""<form>
          <label>What year do you expect to graduate?<input name="question_1"/></label>
          <label>Expected graduation month<select><option>May</option></select></label>
          <label>What degree are you pursuing?<select><option>Bachelor   of Science</option></select></label>
          <label>What school do you attend?<input/></label>
          <label>Where are you currently located?<input/></label>
          <label>What is your earliest start date?<input type="date"/></label>
          <label>What is your major?<input/></label>
          <label>How did you hear about us?<textarea/></label>
          <input type="radio" name="sponsorship_needed" value="No!"/>
          <input type="radio" name="sponsorship_needed" value=" NO "/>
        </form>""")
        result = await filler.fill(page, dict(graduation_date="2027-05-10", school="College",
            degree="Bachelor of Science", city="City", state="ST", earliest_start_date="2027-06-01",
            sponsorship_needed="No"))
        self.assertEqual([c.value for c in page.controls], ["2027", "May", "Bachelor   of Science",
            "College", "City, ST", "2027-06-01", None, None, None, True])
        self.assertEqual(result["unanswered"], ["What is your major?", "How did you hear about us?"])
        self.assertIn("How did you hear about us?", filler.review_label(result["unanswered"][1], 2))
        for label in ("Salary private", "I agree private", "Gender private", "How did you hear about us? private"):
            self.assertNotIn("private", filler.review_label(label, 1))

    async def test_checkbox_scope(self):
        page = Page("""<form>
          <label>Are you open to relocation?<input type="checkbox"/></label>
          <label>Sponsorship needed<input type="checkbox"/></label>
          <label>I certify my eligibility<input type="checkbox" name="work_authorization"/></label>
          <label>Work authorization<input type="checkbox" name="consent"/></label>
          <label>Woman<input type="checkbox" name="gender"/></label>
          <label>Other<input type="checkbox"/></label>
        </form>""")
        for control in page.controls:
            control.data.update(nativeLabel=control.data["label"])
            control.evaluate = AsyncMock(side_effect=[control.data, True])
        page.controls[4].data.update(question="Gender", label="Gender")
        result = await filler.fill(page, dict(willing_to_relocate="Yes", sponsorship_needed="No",
                                               work_authorization="Yes"))
        self.assertEqual(len(result["entered"]), 2)
        self.assertEqual([c.evaluate.await_count for c in page.controls], [2, 2, 1, 1, 1, 1])
        self.assertIs(page.controls[0].evaluate.await_args.args[1], True)
        self.assertIs(page.controls[1].evaluate.await_args.args[1], False)
        self.assertTrue(filler.checkbox_state(page.controls[4].data, "gender", "Woman"))
