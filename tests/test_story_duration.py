import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import server as app

def words(n, word='слово'):
    """Placeholder narration of n words split into 10-word sentences, so the opening passes the hook check."""
    return '. '.join(' '.join([word] * len(range(i, min(n, i + 10)))) for i in range(0, n, 10))


class StoryDurationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.old=app.DATA;app.DATA=Path(self.tmp.name);app.init()
        self.w=app.create({'title':'90 секунд','prompt':'Семейная тайна','count':1,'seconds':90})

    def tearDown(self):
        app.DATA=self.old;self.tmp.cleanup()

    def reply(self,value):
        return {'choices':[{'message':{'content':json.dumps({'parts':[{'title':'Встреча','text':value if value.endswith(('.', '!', '?')) else value + '.','caption':'#история'}]},ensure_ascii=False)}}]}

    def meta(self,count=1):
        return {'choices':[{'message':{'content':json.dumps({'parts':[{'caption':'Она нашла чужое письмо. А вы бы промолчали?','hashtags':['письмо'],
            'cover_title':'Чужое письмо','cover_scene':'Девушка держит письмо на кухне','emotion':'тревога'}]*count},ensure_ascii=False)}}]}

    def plan(self,count):
        return {'choices':[{'message':{'content':json.dumps({'characters':[{'name':'я','role':'внучка','look':'двадцать пять лет, русые волосы'}],
            'conflict':'Наследство','secret':'Письмо','twist':'Бабушка знала','finale':'Правда раскрыта',
             'beats':[{'summary':f'События части {i+1}','ending':'Поступок'} for i in range(count)]},ensure_ascii=False)}}]}

    def test_local_prompt_requires_emotional_dialogue_and_same_part_payoff(self):
        with patch.object(app,'request',side_effect=[self.reply(words(198)),self.meta()]) as request:
            app.generate(self.w)
        messages=request.call_args_list[0].args[1]['messages']
        self.assertIn('эмоциональной прямой речи',messages[0]['content'])
        self.assertIn('Обещанный конфликт обязательно разыграй в этой же части',messages[0]['content'])
        self.assertIn('возмущённой реплики из кульминации этой же части',messages[1]['content'])
        self.assertIn('не копируй их сюжет',messages[0]['content'])

    def test_chat_prompt_uses_emotional_hooks_and_concrete_cliffhangers(self):
        w=app.create({'title':'Хуки','prompt':'Семейная тайна','count':6,'seconds':90,'story_provider':'chatgpt'})
        prompt=app.prepare_chat_job(w['id'],'story')['chat_jobs']['story']['prompt']
        self.assertIn('эмоциональной прямой речи',prompt)
        self.assertIn('возмущённой репликой из кульминации ЭТОЙ ЖЕ части',prompt)
        self.assertIn('ответ или последствие ещё не показаны',prompt)
        self.assertIn('эмоциональная реплика-хук и интригующий финал каждой части',prompt)
        self.assertNotIn('Следующая часть начинается сразу с этой реакции',prompt)

    def test_plan_prepares_hook_and_its_scene_without_changing_schema(self):
        with patch.object(app,'request',return_value=self.plan(1)) as request:
            plan=app.request_plan(self.w)
        self.assertIsNotNone(plan)
        messages=request.call_args.args[1]['messages']
        self.assertIn('хук первой — возмущённая реплика',messages[0]['content'])
        self.assertIn('В summary укажи также хук',messages[1]['content'])
        self.assertIn('сцену этой же части, которая её оправдывает',messages[1]['content'])

    def test_one_sentence_is_rewritten_to_target_volume(self):
        short='Девушка подошла к бабушке и расплакалась.'
        full=words(198)
        with patch.object(app,'request',side_effect=[self.reply(short),self.reply(full),self.meta()]) as request:
            app.generate(self.w)
        self.assertEqual(len(self.w['parts']),1)
        self.assertEqual(app.story_word_count(self.w['parts'][0]['text']),198)
        self.assertEqual(request.call_count,3)
        self.assertEqual(self.w['parts'][0]['caption'],'Часть 1/1 · Она нашла чужое письмо. А вы бы промолчали? #письмо')
        self.assertEqual(self.w['parts'][0]['cover_title'],'Чужое письмо')
        prompt=request.call_args_list[0].args[1]['messages'][1]['content']
        self.assertIn('169–227',prompt)
        self.assertEqual(app.story_timing(self.w,full)['estimated_seconds'],90)
        schema=request.call_args_list[0].args[1]['response_format']['json_schema']['schema']
        paragraphs=schema['properties']['parts']['items']['properties']['paragraphs']
        self.assertEqual(paragraphs['minItems'],1)
        self.assertEqual(paragraphs['maxItems'],6)
        self.assertEqual(paragraphs['items']['minLength'],1)

    def test_repeated_short_replies_never_create_a_completed_story(self):
        with patch.object(app,'request',return_value=self.reply('Одна короткая фраза.')) as request:
            with self.assertRaisesRegex(app.AppError,'Текст неподходящей длины не сохранён'):
                app.generate(self.w)
        self.assertEqual(request.call_count,3)
        self.assertEqual(app.load(self.w['id'])['parts'],[])

    def insertion(self, words, before=1):
        return {'choices': [{'message': {'content': json.dumps({
            'before': before, 'text': ' '.join(['добавление'] * words) + '.'})}}]}

    def test_278_words_expand_to_180_second_target_preserving_ending(self):
        self.w['seconds'] = 180
        self.w['voice']['words_per_minute'] = 147
        short = words(140, 'начало') + '.\n\n' + ' '.join(['финал'] * 138) + '.'
        with patch.object(app, 'request', side_effect=[self.reply(short)] * 3 + [self.insertion(163), self.meta()]) as request:
            app.generate(self.w)
        result = self.w['parts'][0]['text']
        self.assertEqual(app.story_word_count(result), 441)
        self.assertTrue(result.startswith(short.split('\n\n')[0]))
        self.assertTrue(result.endswith(short.split('\n\n')[1]))
        self.assertEqual(request.call_count, 5)

    def test_expansion_accumulates_small_scenes(self):
        short = words(50, 'начало') + '.\n\n' + ' '.join(['финал'] * 50) + '.'
        second = {'choices': [{'message': {'content': json.dumps({
            'before': 2, 'text': ' '.join(['разговор'] * 40) + '.'})}}]}
        with patch.object(app, 'request', side_effect=[self.reply(short)] * 3 + [self.insertion(40), second, self.meta()]):
            app.generate(self.w)
        self.assertEqual(app.story_word_count(self.w['parts'][0]['text']), 180)

    def test_invalid_insertions_never_replace_original_story(self):
        short = words(50, 'начало') + '.\n\n' + ' '.join(['финал'] * 50) + '.'
        with patch.object(app, 'request', side_effect=[self.reply(short)] * 3 + [self.insertion(98, before=0)] * 3):
            with self.assertRaises(app.AppError):
                app.generate(self.w)
        self.assertEqual(app.load(self.w['id'])['parts'], [])

    def test_repair_preserves_title_caption_and_original_revision(self):
        w=app.edit(self.w['id'],{'story_parts':[{'title':'Мой заголовок','text':'Короткая история.','caption':'Мои #хэштеги'}]})
        original_id=w['parts'][0]['id']
        with patch.object(app,'request',return_value=self.reply(words(198))):
            app.repair_story(w)
        saved=app.load(w['id'])
        self.assertEqual(saved['parts'][0]['id'],original_id)
        self.assertEqual(saved['parts'][0]['title'],'Мой заголовок')
        self.assertEqual(saved['parts'][0]['caption'],'Мои #хэштеги')
        self.assertEqual(saved['story_revisions'][0]['parts'][0]['text'],'Короткая история.')

    def test_valid_parts_do_not_trigger_requests(self):
        w=app.edit(self.w['id'],{'story_parts':[{'text':words(198)}]})
        with patch.object(app,'request') as request: app.repair_story(w)
        request.assert_not_called()

    def test_markup_does_not_count_as_spoken_words(self):
        self.assertEqual(app.story_word_count('[nervous] Я [pause 300ms] вернулась. [reset]'),2)

    def test_measured_voice_speed_changes_required_volume(self):
        self.w['voice']['words_per_minute']=100
        limits=app.story_limits(self.w)
        self.assertEqual(limits['target_words'],150)

    def test_structured_paragraphs_become_full_narration(self):
        content={'parts':[{'title':'Встреча','paragraphs':[words(50) + '.']*4,'caption':'#история'}]}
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
        full=words(198)
        with patch.object(app,'request',side_effect=[self.plan(2),self.reply(full),app.AppError('Сервис недоступен')]):
            with self.assertRaises(app.AppError):app.generate(self.w)
        saved=app.load(self.w['id'])
        self.assertEqual(saved['parts'],[])
        self.assertEqual(len(saved['generation_drafts']),1)
        self.assertEqual(saved['story_plan']['beats'][1]['summary'],'События части 2')
        with patch.object(app,'request',side_effect=[self.reply(full),self.meta(2)]) as request:
            app.generate(saved)
        self.assertEqual(request.call_count,2)
        self.assertIn('События части 2',request.call_args_list[0].args[1]['messages'][1]['content'])
        self.assertEqual(len(saved['parts']),2)
        self.assertNotIn('generation_drafts',saved)


    def test_long_title_is_constrained_and_retried_without_truncating_story(self):
        full=words(198)+'.'
        bad=self.reply(full)
        content=json.loads(bad['choices'][0]['message']['content'])
        content['parts'][0]['title']='заголовок'*30
        bad['choices'][0]['message']['content']=json.dumps(content)
        with patch.object(app,'request',side_effect=[bad,self.reply(full),self.meta()]) as request:
            app.generate(self.w)
        self.assertEqual(self.w['parts'][0]['text'],full)
        schema=request.call_args_list[0].args[1]['response_format']['json_schema']['schema']
        self.assertEqual(schema['properties']['parts']['items']['properties']['title']['maxLength'],200)
        self.assertEqual(request.call_count,3)

    def test_wrong_part_marker_is_rejected_and_retried(self):
        full=words(198)+'.'
        bad=self.reply(full+'\n\nЧасть 4/6: Продолжение.')
        with patch.object(app,'request',side_effect=[bad,self.reply(full),self.meta()]) as request:
            app.generate(self.w)
        self.assertEqual(self.w['parts'][0]['text'],full)
        prompt=request.call_args_list[0].args[1]['messages'][1]['content']
        self.assertNotIn('Часть 1/6',prompt)
        self.assertIn('ОДНА самостоятельная история',prompt)

    def test_obvious_unfinished_tail_never_completes_generation(self):
        bad=self.reply('Она наконец решилась,')
        content=json.loads(bad['choices'][0]['message']['content'])
        content['parts'][0]['text']='Она наконец решилась,'
        bad['choices'][0]['message']['content']=json.dumps(content)
        with patch.object(app,'request',return_value=bad) as request:
            with self.assertRaisesRegex(app.AppError,'трёх попыток'):
                app.generate(self.w)
        self.assertEqual(request.call_count,3)
        self.assertEqual(app.load(self.w['id'])['parts'],[])


if __name__=='__main__':unittest.main()
