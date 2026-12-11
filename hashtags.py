"""Hashtag strategy: 3-5 tags per post, built here rather than left to the writer.

Instagram's own guidance is a handful of relevant tags (it caps a post at five), not a wall of them:
tags tell the system what a post is about; they are not reach by volume. Every post therefore gets
  1-2 story tags   the named subject people search for (#JamesWebb, #Ransomware), from the writer;
  2 niche tags     mid-size communities for the category, rotated by story so consecutive posts
                   don't carry an identical block (identical blocks read as spam);
  1 broad tag      the category's big tag.
The vocabulary is curated per category; only tags that are true of ANY story in that category are
added automatically. Writer tags are cleaned (CamelCase, letters/digits only, length), engagement
bait (#follow4follow, #viral, #fyp...) is dropped, duplicates are removed. build() never fails:
a bad tag must not cost the day's post.
"""
from __future__ import annotations
import re

MAX_TAGS = 5
MAX_LEN = 30   # characters after the '#': longer tags are unreadable and unsearched
STORY_TAGS = 2

VOCAB = {  # category -> (broad tag, niche tags)
    'Space': ('#Space', ['#Astronomy', '#SpaceExploration', '#Astrophysics', '#SpaceNews', '#Cosmos', '#SpaceScience']),
    'Physics': ('#Physics', ['#ScienceNews', '#PhysicsNews', '#ScienceExplained', '#PhysicsLovers', '#ScienceDaily']),
    'Biology': ('#Biology', ['#ScienceNews', '#LifeSciences', '#NatureScience', '#ScienceExplained', '#Evolution']),
    'Health & Mind': ('#HealthScience', ['#Psychology', '#Neuroscience', '#BrainScience', '#ScienceNews', '#MedicalResearch', '#ScienceExplained']),
    'Earth & Climate': ('#EarthScience', ['#ClimateScience', '#Climate', '#Environment', '#ScienceNews', '#PlanetEarth', '#ScienceExplained']),
    'Math': ('#Math', ['#Mathematics', '#MathFacts', '#ScienceExplained', '#STEM', '#ScienceNews']),
    'AI': ('#ArtificialIntelligence', ['#AI', '#MachineLearning', '#AINews', '#TechNews', '#FutureTech']),
    'Technology': ('#Technology', ['#TechNews', '#Innovation', '#FutureTech', '#Engineering', '#TechExplained']),
    'Cybersecurity': ('#CyberSecurity', ['#InfoSec', '#DataBreach', '#CyberAttack', '#OnlineSafety', '#TechNews']),
}
DEFAULT = ('#Science', ['#ScienceNews', '#ScienceExplained', '#STEM', '#ScienceDaily', '#Discovery'])
# A niche tag must be true of the story it is put on: tags that name a sub-field or an event ('#DataBreach',
# '#Neuroscience', '#ClimateScience') are offered to the rotation only when the story's own words say so.
CONDITIONAL = {'#DataBreach': r'breach|leak|stolen|exposed', '#CyberAttack': r'attack|hack|ransomware|malware|exploit',
               '#Evolution': r'evol|fossil|ancest|species', '#MachineLearning': r'model|train|learning|neural',
               '#MedicalResearch': r'trial|patient|drug|treatment|disease|clinical|medical|vaccine', '#Psychology': r'psycholog|behaviou?r|mind|mental|memory|emotion',
               '#Neuroscience': r'brain|neuro|nerve|cognit|memory|sleep', '#BrainScience': r'brain|neuro|cognit|memory',
               '#ClimateScience': r'climate|warming|emission|carbon|temperature|ice|sea level', '#Climate': r'climate|warming|emission|carbon|heat',
               '#Environment': r'pollut|forest|ocean|wildlife|plastic|emission|climate|ecosystem|river|reef', '#Astrophysics': r'star|galax|black hole|neutron|supernova|cosm|dark matter',
               '#SpaceExploration': r'mission|launch|rover|probe|spacecraft|astronaut|lander|rocket|orbit', '#AINews': r'.'}
GENERIC = {'science', 'tech', 'technology', 'news', 'facts', 'fact', 'didyouknow', 'knowledge', 'learn', 'education', 'interesting',
           'amazing', 'beyondknown', 'sciencefacts', 'daily', 'world', 'research', 'study', 'new', 'discovery', 'stem'}
BANNED = re.compile(r'follow(4|for|me|back|train)|^follow|like4|likes?for|l4l|f4f|s4s|tagsfor|instagood|instadaily|instalike|picoftheday|photooftheday|'
                    r'^(go(ing|es)?)?viral(post|video|reels?)?$|^fyp|foryou|^explore(page)?$|explorepage|^trending|trending(now)?$|^(insta)?reels?$|^(insta)?igers|'
                    r'comment4|share4|giveaway|^repost|shoutout|^(love|cute|happy|fun|me|life|beautiful|nofilter|tbt|ootd|selfie|like)$', re.I)


def clean(tag):
    """One tag in house form ('#deep space' -> '#DeepSpace', 'AI' -> '#AI'), or '' when it is unusable:
    not text, too short or long, digits only, or engagement bait."""
    if not isinstance(tag, str): return ''
    words = re.findall(r'[A-Za-z0-9]+', tag.replace('_', ' '))
    body = ''.join(w if any(c.isupper() for c in w) else w[:1].upper() + w[1:] for w in words)
    if not 2 <= len(body) <= MAX_LEN or not re.search(r'[A-Za-z]', body) or BANNED.search(body): return ''
    return '#' + body


def valid(tags):
    """True when a final tag list meets the house rules (used by tests and by validate as a last check)."""
    return (isinstance(tags, list) and 1 <= len(tags) <= MAX_TAGS and all(isinstance(t, str) and clean(t) == t for t in tags)
            and len({t.lower() for t in tags}) == len(tags))


def build(tags, category='', topic=''):
    """The post's final hashtags: the writer's story-specific tags (at most STORY_TAGS), two niche tags for
    the category (rotated by topic) and the category's broad tag. Always returns 3-5 valid tags."""
    if isinstance(tags, str): tags = tags.replace(',', ' ').split()
    broad, niche = VOCAB.get(category, DEFAULT)
    house = {t.lower() for b, n in list(VOCAB.values()) + [DEFAULT] for t in [b] + n}
    out, seen = [], set()
    def add(tag):
        if tag and tag.lower() not in seen and len(out) < MAX_TAGS: seen.add(tag.lower()); out.append(tag)
    for t in tags if isinstance(tags, list) else []:  # the story's own subject first: it is what people search for
        t = clean(t)
        if t and t.lower() not in house and t[1:].lower() not in GENERIC and len(out) < STORY_TAGS: add(t)
    text = str(topic or '').lower()
    pool = [t for t in niche if t not in CONDITIONAL or re.search(CONDITIONAL[t], text)]
    pool = pool or ['#ScienceNews', '#ScienceExplained']
    start = sum(map(ord, str(topic or ''))) % len(pool)
    for t in (pool[start:] + pool[:start])[:2]: add(t)
    add(broad)
    for t in pool:  # only when the broad tag duplicated a story tag: keep at least three
        if len(out) >= 3: break
        add(t)
    return out
