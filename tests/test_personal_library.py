"""Local catalogue, typed episode actions and compression without private media."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import compress_media, package_tv, release_tv
from tv_demo.evaluation.household.cli import catalog_for
from tv_demo.television import desktop, server
from tv_demo.television.agent import LocalAgent
from tv_demo.television.catalog import Catalog, PROGRAMMES
from tv_demo.television.device import Television
from tv_demo.television.model_tools import watch_target
from tv_demo.television.session import TVEnvironment
from tv_demo.television.tools import BadArguments, Command, Unavailable


class LocalFiles(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.media = self.root / 'media_sensitive'
        self.media.mkdir()
        self.home = self.root / 'outputs/television'
        self.home.mkdir(parents=True)

    def add(self, name, data=b'example'):
        path = self.media / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def shows(self):
        for name in ('第一季/第001集', '第一季/E02', '第一季/10',
                     'Season 2/S02E01', 'Season 2/第5集'):
            self.add('动画片/江南/' + name + '.mp4')
        self.add('剧集/北方/1.mp4')
        self.add('剧集/北方/2.mp4')
        return Catalog(self.media)


class LibraryTests(LocalFiles):
    def test_stock_episodes_keep_file_ids_progress_search_and_favourites(self):
        with catalog_for(None, True) as cat:
            self.assertEqual((len(cat.items), len(list(cat.works()))), (54, 52))
            row, = cat.search_library(keyword='羊驼奇遇记')
            self.assertEqual((row['title'], row['episodes']), ('羊驼奇遇记', 3))
            self.assertEqual(cat.search_library(keyword='Llamigos'), [row])
            self.assertEqual([p['title'] for p in cat.public() if p['show']==row['show']],
                             [f'羊驼奇遇记 · 第{n}集' for n in range(1,4)])
            prefs = self.root/'progress.json'
            prefs.write_text(json.dumps({'resume':{'lama':7, 'lama2':21}, 'favorites':['lama3','lama2']}))
            tv = Television(cat, prefs)
            self.assertEqual(tv.favorites, ['lama'])
            tv.apply(watch_target(cat, '羊驼奇遇记'))
            self.assertEqual((tv.movie, tv.offset), ('lama2', 21))
            tv.apply(Command('watch', {'step':1}))
            self.assertEqual(tv.movie, 'lama3')
            tv.apply(Command('watch', {'series':'羊驼奇遇记', 'episode':1}))
            self.assertEqual(tv.movie, 'lama')
            for label in ('羊驼奇遇记 02', '羊驼奇遇记 · 第2集'):
                self.assertEqual(watch_target(cat, label).args, {'id':'lama2'})

    def test_private_title_art_and_still_do_not_replace_the_cover_or_ship_with_stock(self):
        stock = self.home / 'media'
        stock.mkdir()
        (stock / 'spring.mp4').touch()
        self.add('动画/片名/01.mp4')
        self.add('动画/片名/02.mp4')
        poster = self.add('动画/片名/cover.jpg')
        cat = Catalog(stock, personal_directory=self.media)
        show, episodes = next(iter(cat.series.items()))
        title = self.add('.titles/' + show + '.png')
        wide = self.add('.titles/' + show + '.backdrop.jpg')
        self.add('.titles/spring.webp')
        self.assertEqual(cat.discover(), 0)
        self.assertEqual(len(cat.items), 3)
        for k in episodes:
            ep = cat.items[k]
            self.assertEqual(cat.files[ep.cover], poster)
            self.assertEqual(cat.files[ep.title_art], title)
            self.assertEqual(cat.files[ep.backdrop], wide)
            self.assertNotIn('media_sensitive', ep.title_art)
        self.assertFalse(cat.items['spring'].title_art)
        self.assertFalse(Catalog(stock).items['spring'].title_art)
        fanart = self.add('动画/片名/fanart.jpg')
        cat.discover()
        self.assertTrue(all(cat.files[cat.items[k].backdrop] == fanart for k in episodes))

    def test_named_seasons_and_flat_episode_labels(self):
        for path in ('海岛/E02', '海岛/E01', '第一季 · 序章/01', '远行/01', 'Season 4 - 回家/01'):
            self.add('动画/旅程/' + path + '.mp4')
        self.add('动画/平原/01.mp4')
        cat = Catalog(self.media)
        flat = next(ep for ep in cat.items.values() if ep.series == '平原')
        self.add('动画/平原/seasons.json', '{"1":"风起"}'.encode())
        self.assertEqual(cat.discover(), 0)
        self.assertEqual(cat.items[flat.id].title, '平原 · 风起 第1集')
        ids = next(ids for ids in cat.series.values() if cat.items[ids[0]].series == '旅程')
        episodes = [cat.items[key] for key in ids]
        self.assertEqual([(e.season, e.season_name, e.episode) for e in episodes], [
            (1, '序章', 1), (2, '海岛', 1), (2, '海岛', 2), (3, '远行', 1), (4, '回家', 1)])

    def test_default_roots_and_explicit_directory(self):
        with patch.object(desktop, 'PROJECT_ROOT', self.root), patch.object(server, 'HOME', self.home):
            self.add('动画片/剧名/cover.jpg')
            self.add('.临时/1.mp4')
            self.assertEqual(server.options([]).media, self.home/'media')
            self.assertEqual(server.options([]).personal_import, self.media)
            self.add('动画片/剧名/第一季/1.MP4')
            args = server.options([])
            self.assertEqual(args.personal_import, self.media)
            self.assertEqual(args.media, self.home/'media')
            self.assertEqual(args.preferences.name, 'library_preferences.json')
            self.assertEqual([p.name for p in args.previous_preferences],
                             ['preferences.json', 'personal_preferences.json'])
            explicit = server.options(['--media', str(self.media)])
            self.assertIsNone(explicit.personal_import)
            self.assertEqual(explicit.preferences.name, 'personal_preferences.json')
            self.assertEqual(explicit.previous_preferences, ())
            custom = server.options(['--preferences', str(self.root/'test.json')])
            self.assertEqual(custom.preferences, self.root/'test.json')
            self.assertEqual(custom.previous_preferences, ())
            self.assertEqual(server.options(['--media', str(self.home/'media')]).media, self.home/'media')
            self.assertIsNone(server.options(['--media', str(self.home/'media')]).personal_import)
            other = self.root/'app'
            (other/'runtime').mkdir(parents=True)
            (other/'runtime/personal_library.txt').write_text(str(self.media), encoding='utf-8')
            installed = server.options(['--home', str(other)])
            self.assertEqual(installed.media, other/'media')
            self.assertEqual(installed.personal_import, self.media)

    def test_both_roots_discovery_order_ids_and_rotation(self):
        stock = self.home/'media'
        stock.mkdir()
        for key in PROGRAMMES:
            (stock/(key+'.mp4')).touch()
            (stock/(key+'.json')).write_text('{"seconds":125}', encoding='utf-8')
        catalog = Catalog(stock, personal_directory=self.media)
        stock_ids = list(catalog.items)
        self.assertEqual(stock_ids, list(PROGRAMMES))
        self.assertEqual(len(catalog.channels), 14)
        clocks = catalog.guide(100)
        self.add('spring.mp4')
        self.add('spring.json', b'{"seconds":100}')
        solo = self.shows()
        self.assertEqual(catalog.discover(), len(solo.items))
        self.assertEqual(catalog.discover(), 0)
        self.assertEqual(list(catalog.items), list(solo.items)+stock_ids)
        self.assertEqual(catalog.series, {**solo.series, 'caminandes': ('lama', 'lama2', 'lama3')})
        self.assertEqual(catalog.guide(100), clocks)
        self.assertNotEqual(catalog.items['spring'].title, 'spring')
        self.assertEqual(next(iter(catalog.items.values())).title, 'spring')
        self.assertTrue(all(not catalog.items[k].personal for c in catalog.channels.values() for k in c.lineup))
        self.assertFalse(Catalog(self.root/'empty', personal_directory=self.media).channels)
        tv = Television(catalog)
        tv.apply(Command('watch', {'series':'江南','season':2,'episode':5}))
        self.assertIn(tv.movie, solo.items)
        tv.apply(Command('watch', {'id':'spring'}))
        self.assertEqual(tv.movie, 'spring')

    def test_identical_series_paths_have_independent_covers_and_episodes(self):
        stock = self.home/'media'
        path = '电视剧/节目/第一季/E01.mp4'
        self.add(path)
        self.add('电视剧/节目/cover.jpg', b'personal')
        (stock/path).parent.mkdir(parents=True)
        (stock/path).touch()
        (stock/'电视剧/节目/cover.jpg').write_bytes(b'stock')
        catalog = Catalog(stock, personal_directory=self.media)
        private, public = catalog.items.values()
        self.assertNotEqual(private.show, public.show)
        self.assertNotEqual(private.video, public.video)
        self.assertEqual([catalog.files[i.cover].read_bytes() for i in (private, public)], [b'personal', b'stock'])
        self.assertIsNone(catalog.neighbour(private.id, 1))

    def test_shared_progress_and_favorites_are_seeded_only_once(self):
        stock = self.home/'media'
        stock.mkdir()
        (stock/'spring.mp4').touch()
        self.add('电视剧/江南/1.mp4')
        self.add('电视剧/江南/2.mp4')
        catalog = Catalog(stock, personal_directory=self.media)
        show, = catalog.series
        first, second = catalog.series[show]
        older, newer, combined = (self.root/name for name in ('old.json','new.json','combined.json'))
        older.write_text(json.dumps(dict(volume=30, favorites=['spring'], resume={'spring':13})))
        newer.write_text(json.dumps(dict(volume=19, favorites=[first], resume={second:42},
                                         last_episodes={show:second})))
        os.utime(older, (1, 1))
        def load():
            return Television(catalog, combined, previous_preferences=(newer, older))
        tv = load()
        self.assertEqual(tv.volume, 19)
        self.assertEqual(tv.favorites, [first,'spring'])
        self.assertEqual(list(tv.resume), ['spring', second])
        tv.apply(Command('watch', {'series':'江南'}))
        self.assertEqual((tv.movie, tv.offset), (second, 42))
        tv.apply(Command('favorite', {'enabled':False}))
        self.assertEqual(load().favorites, ['spring'])
        self.assertEqual(json.loads(newer.read_text())['favorites'], [first])

    def test_evaluation_and_release_do_not_discover_personal_media(self):
        self.add('spring.mp4', b'not the stock movie')
        self.add('个人/剧名/01.mp4')
        with catalog_for(self.media, True) as sample:
            self.assertEqual(set(sample.items), set(PROGRAMMES))
            self.assertEqual(sample.series, {'caminandes': ('lama', 'lama2', 'lama3')})
            self.assertNotEqual(sample.directory, self.media)
        (self.home/'media').mkdir()
        for ext, data in [('mp4',b'1234ftypabcdefgh'),('jpg',b'\xff\xd8\xffabcd'),('json',b'{"seconds":10}')]:
            (self.home/'media'/('spring.'+ext)).write_bytes(data)
        for src, rel in package_tv.media_files(self.home, PROGRAMMES):
            self.assertEqual(src.parent, self.home/'media')
            self.assertEqual(rel.parent, Path('media'))
        self.assertEqual(release_tv.media(self.home, ['spring'])['spring.mp4'], self.home/'media/spring.mp4')
        with catalog_for(self.home/'media', False) as standard:
            self.assertEqual(list(standard.items), ['spring'])
        self.assertFalse(any('media_sensitive' in path.parts for path in package_tv.software(['macos-arm64'])))

    def test_nested_layout_labels_and_missing_episodes(self):
        self.add('动画片/江南/cover.webp')
        self.add('动画片/江南/第十季/第十一集.mov')
        self.add('电影/夜航.mp4')
        self.add('夜航.mp4')
        self.add('动漫/四季/S01E02.mp4')
        self.add('动漫/四季/S02E01.mp4')
        self.add('电视剧/古城/第二季/01.mp4')
        catalog = self.shows()
        ids = next(keys for keys in catalog.series.values() if catalog.items[keys[0]].series=='江南')
        self.assertEqual([(catalog.items[k].season,catalog.items[k].episode) for k in ids],
                         [(1,1),(1,2),(1,10),(2,1),(2,5),(10,11)])
        self.assertEqual(len({catalog.items[k].cover for k in ids}), 1)
        self.assertEqual(catalog.files[catalog.items[ids[0]].cover].name, 'cover.webp')
        self.assertEqual({p.genre for p in catalog.items.values()}, {'动画','电视剧','电影','本地'})
        self.assertEqual(len([p for p in catalog.items.values() if not p.show]), 2)
        self.assertEqual(len(catalog.series), 4)
        self.assertEqual(catalog.discover(), 0)
        self.add('动画片/江南/第一季/03.mp4')
        self.assertEqual(catalog.discover(), 1)
        self.assertEqual(catalog.items[catalog.neighbour(ids[1],1)].episode,3)
        self.assertIsNone(catalog.neighbour(ids[-1],1))
        self.assertEqual(set(catalog.items), set(Catalog(self.media).items))

    def test_personal_names_do_not_pick_up_demo_metadata_or_collide(self):
        self.add('spring.mp4')
        self.add('spring.mov')
        items = Catalog(self.media).items
        self.assertEqual(len(items), 2)
        self.assertNotIn('spring', items)
        self.assertEqual({p.title for p in items.values()}, {'spring'})
        self.assertTrue(all(p.genre == '本地' for p in items.values()))

    def test_series_is_one_favourite_even_if_earlier_episodes_arrive(self):
        self.add('电视剧/江南/2.mp4')
        self.add('电视剧/江南/5.mp4')
        tv = Television(Catalog(self.media), self.root/'saved.json')
        env = TVEnvironment(tv)
        tv.apply(Command('watch', {'series':'江南','episode':5}))
        tv.apply(Command('favorite', {'enabled':True}))
        self.assertEqual(tv.catalog.items[tv.favorites[0]].episode, 2)
        self.add('电视剧/江南/1.mp4')
        env.library(discover=True)
        self.assertEqual([tv.catalog.items[k].episode for k in tv.favorites], [1])
        self.assertEqual(Television(Catalog(self.media), tv.preferences).favorites, tv.favorites)
        tv.apply(Command('favorite', {'enabled':False}))
        self.assertFalse(tv.favorites)

    def test_hidden_and_linked_files_never_become_episodes(self):
        self.add('电视剧/本剧/1.mp4')
        self.add('电视剧/本剧/.cache/2.mp4')
        self.add('电视剧/本剧/.3.mp4')
        outside = self.root / 'elsewhere'
        outside.mkdir()
        (outside/'4.mp4').touch()
        try:
            (self.media/'other').symlink_to(outside, target_is_directory=True)
            (self.media/'4.mp4').symlink_to(outside/'4.mp4')
        except OSError:
            pass  # Windows developer mode may be disabled.
        self.assertEqual(len(Catalog(self.media).items),1)

    def test_thumbnail_and_duration_cache(self):
        first = self.add('电影/云.mp4')
        self.add('动画/小城/1.mp4')
        self.add('动画/小城/cover.png')
        cfg = dict(ffmpeg='ffmpeg', cache=self.home/'runtime/cache')
        result = subprocess.CompletedProcess([], 0, b'\xff\xd8preview', b'Duration: 01:02:03.50, start: 0')
        with patch('tv_demo.television.media.subprocess.run', return_value=result) as run:
            catalog = Catalog(self.media, **cfg)
            self.assertEqual(run.call_count, 2)
            self.assertEqual({item.seconds for item in catalog.items.values()}, {3723.5})
            for item in catalog.items.values():
                poster = catalog.files[item.cover]
                self.assertEqual(poster.parent, self.media/'动画/小城' if item.show else cfg['cache'])
            self.assertEqual(Catalog(self.media, **cfg).items, catalog.items)
            self.assertEqual(run.call_count, 2)
            first.write_bytes(b'changed source bytes')
            Catalog(self.media, **cfg)
            self.assertEqual(run.call_count, 3)
        self.assertFalse(list(self.media.rglob('*.json')))

    def test_watch_episode_persists_across_restart_and_back(self):
        catalog = self.shows()
        prefs = self.root / 'view.json'
        env = TVEnvironment(Television(catalog, prefs, clock=lambda:100))
        first = env.remote(dict(name='watch', args={'series':'江南','season':2,'episode':5}))['state']['playing']
        self.assertTrue(env.checkpoint(dict(serial=first['serial'],id=first['id'],position=19)))
        env.remote(dict(name='watch',args={'series':'北方','episode':2}))
        other = Television(Catalog(self.media), prefs, clock=lambda:100)
        other.apply(Command('watch', {'series':'江南'}))
        self.assertEqual(other.movie, first['id'])
        self.assertEqual(other.offset, 19)
        other.apply(Command('watch', {'step':-1}))
        self.assertEqual(other.catalog.items[other.movie].episode,1)
        other.apply(Command('watch', {'episode':5}))
        self.assertEqual(other.offset,19)
        other.apply(Command('watch', {'series':'北方'}))
        self.assertEqual(other.catalog.items[other.movie].episode,2)

    def test_end_once_across_seasons_then_return_and_replay(self):
        tv = Television(self.shows(), clock=lambda:123)
        env = TVEnvironment(tv)
        stream = StringIO()
        snap = env.snapshot()
        with env.record(stream):
            env.remote(dict(name='watch',args={'series':'江南','episode':10}))
            ended = dict(name='ended',args={'serial':tv.media_serial,'id':tv.movie})
            env.remote(ended)
            self.assertEqual(tv.catalog.items[tv.movie].season,2)
            self.assertEqual(tv.catalog.items[tv.movie].episode,1)
            at = tv.state()
            env.remote(ended)
            self.assertEqual(tv.state(),at)
            env.remote(dict(name='watch', args={'step':1}))
            env.remote(dict(name='ended',args={'serial':tv.media_serial}))
            self.assertEqual(tv.page,'home')
        self.assertEqual(env.replay(snap,stream.getvalue().splitlines()).state(),tv.state())

    def test_guards_and_snapshot(self):
        tv = Television(self.shows(),clock=lambda:0)
        env = TVEnvironment(tv)
        env.remote(dict(name='watch',args={'series':'江南','episode':1}))
        snap = env.snapshot()
        before = tv.state()
        for args in ({'episode':0},{'step':True},{'step':0},{'series':'江南','genre':'动画'},
                     {'episode':'2'},{'episode':3,'step':1}):
            with self.assertRaises(BadArguments):
                tv.apply(Command('watch',args))
        for args in ({'series':'不存在'},{'step':-1},{'episode':3},{'series':'江南','season':6}):
            with self.assertRaises(Unavailable):
                tv.apply(Command('watch',args))
        self.assertEqual(tv.state(),before)
        tv.apply(Command('watch',{'step':1}))
        env.reset(snap)
        self.assertEqual(tv.last_episodes,before['last_episodes'])
        self.assertEqual(tv.movie,before['playing']['id'])


class AssistantTests(LocalFiles):
    def respond(self, env, query, *choices):
        replies = [{'choices':[{'message':{'content':json.dumps(c,ensure_ascii=False)}}]}
                   for c in choices]
        with patch.object(env.agent, '_request', side_effect=replies) as send:
            result = env.converse({'text':query})
            self.assertEqual(send.call_count, len(choices))
            for call in send.call_args_list:
                self.assertEqual(call.args[1]['response_format']['type'], 'json_schema')
            return result

    def test_lookup_is_read_only_and_results_are_works_not_episodes(self):
        self.add('动画/山海奇遇/第1集.mp4')
        self.add('动画/山海奇遇/第2集.mp4')
        self.add('电影/山海漫游.mp4')
        env = TVEnvironment(Television(Catalog(self.media), clock=lambda: 100))
        before = env.state()
        result = self.respond(env, '有什么动画片？', {'类别':'查片'}, {'检索词':'动画片'})
        self.assertEqual(result['trace']['tool'], {'name':'search_library', 'args':{'genre':'动画片'}})
        self.assertEqual(result['trace']['changes'], {})
        self.assertIn('《山海奇遇》', result['reply'])
        self.assertEqual([row['episodes'] for row in result['trace']['matches']], [2])
        found = env.remote({'name':'search_library', 'args':{'keyword':'山海'}})
        self.assertEqual({r['title'] for r in found['trace']['matches']}, {'山海奇遇', '山海漫游'})
        empty = env.remote({'name':'search_library', 'args':{'keyword':'漫游','genre':'动画片'}})
        self.assertEqual(empty['trace']['matches'], [])
        self.assertEqual(env.state(), before)

    def test_only_unambiguous_model_title_is_played(self):
        self.add('动画/山海奇遇/第1集.mp4')
        self.add('动画/山海奇遇/第2集.mp4')
        self.add('电影/山海漫游.mp4')
        env = TVEnvironment(Television(Catalog(self.media), clock=lambda: 100))
        def watch(title):
            return self.respond(env, '一个与片名无关的请求', {'类别':'其他'}, {'意图':'播放'},
                                {'操作':'播放','功能':'播放','参数':title})
        self.assertEqual(watch('奇遇')['trace']['tool']['args'], {'series':'山海奇遇'})
        before = env.state()
        ambiguous = watch('山海')
        self.assertFalse(ambiguous['ok'])
        self.assertIn('山海漫游', ambiguous['reply'])
        self.assertEqual(before, env.state())
        self.assertTrue(watch('漫游')['ok'])
        self.assertEqual(env.tv.catalog.items[env.tv.movie].title, '山海漫游')

    def test_raw_does_not_classify_even_with_series_and_personal_media(self):
        tv = Television(self.shows(), clock=lambda: 0)
        env = TVEnvironment(tv)
        env.configure({"strategy": "raw"})
        request = {"name": "watch", "args": {"series": "江南", "season": 2, "episode": 5}}
        with patch("tv_demo.television.policies.plan_series", side_effect=AssertionError):
            result = self.respond(env, "播放北方第一集", request)
        self.assertEqual(result["trace"]["tool"], request)
        self.assertEqual(result["trace"]["model_calls"], 1)
        self.assertNotIn("江南", result["trace"]["inference"][0]["messages"][0]["content"])
        self.assertEqual(tv.catalog.items[tv.movie].episode, 5)

    def test_app_selects_episode_and_parameters(self):
        tv = Television(self.shows(), clock=lambda:0)
        env = TVEnvironment(tv, LocalAgent(None))
        # Deliberately contradict the text. Only the output is bound.
        result = self.respond(env, '播放北方第一集', {'类别':'剧集'}, {'集数':'有'},
                              {'剧名':'江南', '选集':'第二季第5集'})
        self.assertEqual(result['trace']['tool'], {'name':'watch','args':{
            'series':'江南','season':2,'episode':5}})
        self.assertEqual(tv.catalog.items[tv.movie].episode, 5)
        first = tv.movie
        env.checkpoint(dict(serial=tv.media_serial,id=first,position=42))
        switched = self.respond(env, '下一集', {'类别':'上下集'}, {'集数':'无'},
                                {'操作':'上一集'})
        self.assertEqual(switched['trace']['tool'], {'name':'watch','args':{'step':-1}})
        self.assertEqual(tv.catalog.items[tv.movie].episode, 1)
        self.respond(env, '看上次那部', {'类别':'剧集'}, {'集数':'有'},
                     {'剧名':'当前剧','选集':'第五集'})
        self.assertEqual(tv.movie, first)
        env.remote(dict(name='watch',args={'series':'北方'}))
        self.respond(env, '接着看江南', {'类别':'剧集'}, {'集数':'无'},
                     {'类型':'按剧名续播'}, {'剧名':'江南'})
        self.assertEqual(tv.movie, first)
        self.assertEqual(tv.offset, 42)

    def test_explicit_series_survives_focus_refresh_but_not_a_remote_switch(self):
        tv = Television(self.shows(), clock=lambda:0)
        env = TVEnvironment(tv)
        first = env.remote(dict(name='watch', args={'series':'江南', 'season':2, 'episode':5}))
        key = first['state']['playing']['id']
        env.checkpoint(dict(serial=tv.media_serial, id=key, position=42))
        env.remote(dict(name='navigate', args={'page':'library'}))
        other = next(k for k, v in tv.catalog.items.items() if v.series == '北方')
        proposal = {'plan':{'功能':'剧集','操作':'续播','参数':{'剧名':'江南'}}}

        def focus_update(*args):
            env.focus({'id':other})
            return proposal

        with patch('tv_demo.television.policies.plan_series', side_effect=focus_update):
            result = env.converse({'text':'接着看江南'})
        self.assertTrue(result['ok'], result['trace']['reply'])
        self.assertEqual((tv.movie, tv.offset), (key, 42))

        def switch(*args):
            env.remote(dict(name='watch', args={'id':other}))
            return proposal

        with patch('tv_demo.television.policies.plan_series', side_effect=switch):
            result = env.converse({'text':'接着看江南'})
        self.assertEqual(result['trace']['result'], 'stale')
        self.assertEqual(tv.movie, other)

    def test_invalid_model_episode_does_not_write_or_retry(self):
        tv = Television(self.shows(), clock=lambda:0)
        env = TVEnvironment(tv)
        before = tv.state()
        for choice in ({'剧名':'江南','选集':'第0集'}, {'剧名':'江南','选集':'第3集'},
                       {'剧名':'未知','选集':'第1集'}, {'剧名':'当前剧','选集':'第1集'},
                       {'剧名':'江南','选集':'第一季第1集然后关机'}, {'选集':1}):
            result = self.respond(env, '播放江南第一集', {'类别':'剧集'}, {'集数':'有'}, choice)
            self.assertFalse(result['ok'])
            self.assertEqual(before, tv.state())

    def test_app_uses_the_same_router_without_series(self):
        self.add('电影/夏夜.mp4')
        env = TVEnvironment(Television(Catalog(self.media)))
        result = self.respond(env, '播放夏夜', {'类别':'其他'}, {'意图':'播放'}, {'操作':'播放','功能':'播放','参数':'夏夜'})
        self.assertTrue(result['ok'])
        self.assertEqual(result['trace']['model_calls'], 3)
        self.assertEqual(env.tv.catalog.items[env.tv.movie].title, '夏夜')


class CompressionTests(LocalFiles):
    def test_presets_and_streams(self):
        for name, size, crf in (('compact','720','28'),('balanced','720','24'),('hq','1080','22')):
            cmd = compress_media.ffmpeg_command('ffmpeg','a.mkv','b.mp4',name)
            for key, expected in (('-crf',crf),('-movflags','+faststart'),
                                  ('-c:v','libx264'),('-c:a','aac'),('-pix_fmt','yuv420p')):
                self.assertEqual(cmd[cmd.index(key)+1],expected)
            self.assertIn(size, cmd[cmd.index('-vf')+1])
            self.assertIn('-n',cmd)
            self.assertNotIn('-b:v',cmd)

    def test_preview_convert_and_resume(self):
        source = self.root / '源目录'
        episode = source/'动画片/无声/第一季/第03集.mkv'
        episode.parent.mkdir(parents=True)
        episode.write_bytes(b'source')
        (episode.parent.parent/'cover.jpg').write_bytes(b'poster')
        args = [str(source),'--out',str(self.media/'converted')]
        output = self.media/'converted/动画片/无声'
        final = output/'第一季/第03集.mp4'
        calls = []
        def encode(cmd, **kwargs):
            calls.append(cmd)
            self.assertFalse(final.exists())
            self.assertEqual(cmd[cmd.index('-crf')+1],'24')
            Path(cmd[-1]).write_bytes(b'mp4')
        with redirect_stdout(StringIO()), patch.object(desktop,'executable',return_value='ffmpeg'), \
             patch('subprocess.check_output',return_value=b' V libx264  A aac'), \
             patch('subprocess.run',side_effect=encode):
            self.assertEqual(compress_media.main([*args,'--dry-run']),0)
            self.assertFalse((self.media/'converted').exists())
            self.assertFalse(calls)
            self.assertEqual(compress_media.main(args),0)
            self.assertEqual(compress_media.main(args),0)
            self.assertEqual(len(calls),1)
        self.assertEqual(episode.read_bytes(),b'source')
        self.assertEqual(final.read_bytes(),b'mp4')
        self.assertEqual((output/'cover.jpg').read_bytes(),b'poster')

    def test_failed_conversion_never_publishes_partials(self):
        src = self.add('a.avi')
        dest = self.root/'out/a.mp4'
        def interrupt(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b'partial')
            raise subprocess.CalledProcessError(1,cmd)
        with patch('subprocess.run',side_effect=interrupt), self.assertRaises(subprocess.CalledProcessError):
            compress_media.convert('ffmpeg',src,dest,'compact')
        self.assertFalse(dest.exists())
        self.assertFalse(list(dest.parent.iterdir()))
        self.assertEqual(src.read_bytes(),b'example')

    def test_no_recursive_output_or_stem_collision(self):
        self.add('剧/01.mp4')
        self.add('剧/01.mkv')
        for dst in (self.media, self.media/'child', self.root, self.root/'out'):
            with self.assertRaises(ValueError):
                list(compress_media.plan(self.media,dst))
