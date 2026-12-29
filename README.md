# Mia Jobia

Finds open jobs in editing, writing, publishing and related fields, and shows them on one page in the browser.
English jobs come first, then Hebrew ones. Remote jobs are included when they can be done from Israel.
Everything runs on this Mac: the list of jobs is stored only here.

## Set up a Mac (once, about 15 minutes)

1. **Open Terminal.** Press `Cmd + Space`, type `Terminal`, press Enter. The commands below are pasted there, one at a time, each followed by Enter.

2. **Install Git**, which downloads the app and its updates:
   ```
   xcode-select --install
   ```
   Click *Install* in the window that opens and wait until it finishes. "Already installed" is fine too.

3. **Install Python.** Open <https://www.python.org/downloads/>, click the yellow *Download Python* button, open the downloaded file and
   click through the installer. Then close Terminal, open it again, and check:
   ```
   python3 --version
   ```
   It should show 3.10 or higher.

4. **Download the app** into the home folder:
   ```
   git clone https://github.com/KapachYehonatan/mia-job-search.git ~/mia-job-search
   ```
   Keep it there. Folders such as Desktop and Documents may make macOS ask for permissions.

5. **Put an icon on the Desktop:**
   ```
   ln -s ~/mia-job-search/start.command ~/Desktop/"Mia Jobia.command"
   ```

6. **Let its window close by itself.** In Terminal, open *Terminal > Settings > Profiles > Shell* and set *When the shell exits* to
   *Close if the shell exited cleanly*. Without this, an empty window is left behind after each use.

7. **Open it:** double-click *Mia Jobia* on the Desktop. The first start takes a minute or two, because it installs what the app needs.

If macOS says the file cannot be opened, go to *System Settings > Privacy & Security*, scroll down and click *Open Anyway*.

## Every day

- Double-click *Mia Jobia*. The page opens at <http://127.0.0.1:8766>, and the first opening of the day starts a search.
- Jobs appear while the search runs. The main part takes about 5 minutes. Then one slow site (Jobify360) is read for about 15 more,
  during which the page can already be used.
- The buttons at the top filter the list by language, field and remote work.
- Click a title to open the ad. Click × to remove a job for good.
- A Terminal window opens together with the page. There is nothing to do in it, only leave it open.
- To quit, close the page. The app stops and its Terminal window closes within about 20 seconds. If a search is running,
  it is finished first, so the window stays a while longer.
- Keep the Mac awake during a search.

What the notes beside a job mean:

| Note | Meaning |
|---|---|
| New | Found in the last search |
| Asks for Hebrew | The ad is in English, but asks for good Hebrew |
| Hebrew ad | The title is in English, but the ad is in Hebrew |
| Strong English | The ad is in Hebrew, but asks for very good English |
| LinkedIn | The link could not be checked, because LinkedIn does not allow it |

## Where it searches

| | Read in full in every search | Searched with general words | Links only |
|---|---|---|---|
| **Israel** | Job boards and careers pages of over 300 employers, with more added as searches find them; Israeli Tech Map; Nefesh B'Nefesh; Secret Tel Aviv; Janglo (newest ads in Writing, Marketing and Social Media) | Drushim, JobMaster | LinkedIn, AllJobs |
| **Remote, open to Israel** | Himalayas, We Work Remotely (3 lists), Remotive | | LinkedIn |

Jobify360, which repeats ads from LinkedIn, AllJobs and Drushim, is read slowly, a part of it in every search.

## Updates

There is nothing to do: each start downloads the latest version. The list of jobs and the removed jobs are not affected.
Without internet, the version already on the Mac opens.

## When something is wrong

Click *Search log* at the bottom of the page and send its text to whoever maintains the app.
If the page does not open at all, send the text of the Terminal window instead.

To start over with an empty list, close the app and delete the `data` folder inside `mia-job-search`. Removed jobs will show up again.

## For the developer

```
pip install -r requirements.txt
python -m src.app        # the page, which also starts searches
python -m src.collect    # one search, without the page
python -m pytest         # tests
```

Every push to `main` reaches the Mac at its next start, so run the tests first. GitHub also runs them on macOS, including `start.command`.

| File | Role |
|---|---|
| `config.json` | Title rules, search words, employers to watch, links |
| `src/collect.py` | One search, from reading the boards to closing old jobs |
| `src/company_boards.py`, `src/known_boards.csv` | Readers of the services that companies use for their job boards, and the boards known at the start |
| `src/job_sites.py` | Readers of public job sites |
| `src/jobify.py` | Slow reader of Jobify360 |
| `src/pages.py` | Reader of employers' own careers pages |
| `src/discover.py` | Finds more employers: those behind relevant ads, Israeli organisations from Wikidata, and companies from the Israeli Tech Map |
| `src/filters.py`, `src/leads.py`, `src/verify.py` | Which jobs are kept, how they are stored, and whether their links work |
| `src/app.py`, `src/app.html`, `src/static/` | The page and its drawings |

The repository is public and `data/` is ignored by Git. Never commit anything personal.

**Sources.** AllJobs and LinkedIn do not allow automated reading, so they are only linked at the bottom of the page. Jobify360 refuses
frequent requests, so it is read slowly, a part in every search, starting with the pages that were not read for the longest time.
Company data: [Israeli Tech Map](https://github.com/mluggy/techmap) (ODbL) and [Wikidata](https://www.wikidata.org) (CC0).
