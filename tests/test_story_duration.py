import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server as app


class StoryDurationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.old=app.DATA;app.DATA=Path(self.tmp.name);app.init()
        self.w=app.create({'title':'90 секунд','prompt':'Семейная тайна','count':1,'seconds':90})

    def tearDown(self):
        app.DATA=self.old;self.tmp.cleanup()

    def reply(self,value):
        return {'choices':[{'message':{'content':json.dumps({'parts':[{'title':'Встреча','text':value,'caption':'#история'}]},ensure_ascii=False)}}]}

    def test_one_sentence_is_rewritten_to_target_volume(self):
        short='Девушка подошла к бабушке и расплакалась.'
        full=' '.join(['слово']*198)
        with patch.object(app,'request',side_effect=[self.reply(short),self.reply(full)]) as request:
            app.generate(self.w)
        self.assertEqual(len(self.w['parts']),1)
        self.assertEqual(app.story_word_count(self.w['parts'][0]['text']),198)
        self.assertEqual(request.call_count,2)
        prompt=request.call_args_list[0].args[1]['messages'][1]['content']
        self.assertIn('169–227',prompt)
        self.assertEqual(app.story_timing(self.w,full)['estimated_seconds'],90)
        schema=request.call_args_list[0].args[1]['response_format']['json_schema']['schema']
        paragraphs=schema['properties']['parts']['items']['properties']['paragraphs']
        self.assertEqual(paragraphs['minItems'],4)
        self.assertEqual(paragraphs['maxItems'],4)
        self.assertGreater(paragraphs['items']['minLength'],200)

    def test_repeated_short_replies_never_create_a_completed_story(self):
        with patch.object(app,'request',return_value=self.reply('Одна короткая фраза.')) as request:
            with self.assertRaisesRegex(app.AppError,'Короткий текст не принят'):
                app.generate(self.w)
        self.assertEqual(request.call_count,3)
        self.assertEqual(app.load(self.w['id'])['parts'],[])

    def test_repair_preserves_title_caption_and_original_revision(self):
        w=app.edit(self.w['id'],{'story_parts':[{'title':'Мой заголовок','text':'Короткая история.','caption':'Мои #хэштеги'}]})
        original_id=w['parts'][0]['id']
        with patch.object(app,'request',return_value=self.reply(' '.join(['слово']*198))):
            app.repair_story(w)
        saved=app.load(w['id'])
        self.assertEqual(saved['parts'][0]['id'],original_id)
        self.assertEqual(saved['parts'][0]['title'],'Мой заголовок')
        self.assertEqual(saved['parts'][0]['caption'],'Мои #хэштеги')
        self.assertEqual(saved['story_revisions'][0]['parts'][0]['text'],'Короткая история.')

    def test_valid_parts_do_not_trigger_requests(self):
        w=app.edit(self.w['id'],{'story_parts':[{'text':' '.join(['слово']*198)}]})
        with patch.object(app,'request') as request: app.repair_story(w)
        request.assert_not_called()

    def test_markup_does_not_count_as_spoken_words(self):
        self.assertEqual(app.story_word_count('[nervous] Я [pause 300ms] вернулась. [reset]'),2)

    def test_measured_voice_speed_changes_required_volume(self):
        self.w['voice']['words_per_minute']=100
        limits=app.story_limits(self.w)
        self.assertEqual(limits['target_words'],150)

    def test_structured_paragraphs_become_full_narration(self):
        content={'parts':[{'title':'Встреча','paragraphs':[' '.join(['слово']*50)]*4,'caption':'#история'}]}
        with patch.object(app,'request',return_value={'choices':[{'message':{'content':json.dumps(content)}}]}):
            app.generate(self.w)
        self.assertEqual(app.story_word_count(self.w['parts'][0]['text']),200)
        self.assertEqual(self.w['parts'][0]['text'].count('\n\n'),3)

    def test_failed_repair_keeps_originals(self):
        w=app.edit(self.w['id'],{'story_parts':[{'text':'Исходная фраза.'}]})
        with patch.object(app,'request',return_value=self.reply('Всё ещё коротко.')):
            with self.assertRaises(app.AppError):app.repair_story(w)
        self.assertEqual(app.load(w['id'])['parts'][0]['text'],'Исходная фраза.')

    def test_generation_resumes_validated_parts_after_service_failure(self):
        self.w['count']=2
        full=' '.join(['слово']*198)
        with patch.object(app,'request',side_effect=[self.reply(full),app.AppError('Сервис недоступен')]):
            with self.assertRaises(app.AppError):app.generate(self.w)
        saved=app.load(self.w['id'])
        self.assertEqual(saved['parts'],[])
        self.assertEqual(len(saved['generation_drafts']),1)
        with patch.object(app,'request',return_value=self.reply(full)) as request:
            app.generate(saved)
        self.assertEqual(request.call_count,1)
        self.assertEqual(len(saved['parts']),2)
        self.assertNotIn('generation_drafts',saved)


if __name__=='__main__':unittest.main()
