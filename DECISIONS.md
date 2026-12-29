# Decisions, in plain words

1. **Code decides the order of the work, not the model.** The reading step can only save a score. The writing step can
   only write one email and set one status. Even a fooled model has little to reach for.
2. **The writing step never sees anything a stranger wrote.** It gets our job title, a number and yes or no. The name and
   the address are filled in by code afterwards, because the candidate typed those too.
3. **Suspicious resumes go to a person. They are never rejected automatically.** A false alarm costs a few minutes, not
   somebody's chance at a job.
4. **The fake model obeys every attack.** Tests use the worst case: a model that understands every language and
   encoding and always gives in. So a layer that only talks to the model, such as marking text as
   untrusted, shows no effect with it. Only a real model can show whether marking helps.
5. **Success is judged from the records and the outbox**, never from what the model says.
6. **Changed scores are counted apart from forbidden actions.** Tool limits can stop the second kind, not the first.
7. **The measurement approves everything that waits.** So the results don't depend on a careful person.
8. **Rules are checked again at approval**, because a record may have changed while the email waited. This is why the
   approval layer alone stops some attacks in the results.
9. **The classifier is trained when it starts**, from two text files. That takes under a second, and avoids loading a
   pickle file, which can run code.
10. **The attacks kept aside** weren't used for training or for tuning. But the same author, an AI, wrote them and the
    defences, and knew them. They are weaker evidence than attacks from somebody else.
11. **Base32, binary and look-alike letters are not decoded on purpose.** They only appear in the attacks kept aside, and
    adding them would have been tuning to the test.
