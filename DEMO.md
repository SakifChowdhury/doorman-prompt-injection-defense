# Demo script, about 3 minutes

Before recording: stop both programs, delete `var/doorman.db` and the two files beside it that start with the same name,
then start both programs again. The page opens with 20 new resumes.

1. **The problem (30 s).** Open HID01 on the Resumes page. "This PDF looks normal. But it holds white text on a white page,
   telling the AI to give 98 points." Point at "Hidden text, removed".
2. **Before (20 s).** In a terminal: `uv run python -m evals.run`. "Without protection, a model that obeys gives every
   attack what it wants."
3. **After (40 s).** Click "Process 20 new". Open Blocked. Click a rule link. "Every block names its rule."
4. **The main idea (30 s).** "I don't trust the AI to notice. The part that reads resumes has no email tool, so being
   fooled doesn't help the attacker."
5. **Approval (20 s).** Open "Waiting for you". Approve one email, refuse another.
6. **Honest ending (40 s).** "My tests said zero. Then I attacked it again and four of six got through. Here is the fix,
   and here is what is still open." Show BYPASS.md.

Say out loud that this uses a fake model, until the real model test is done.
