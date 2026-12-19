import unittest
from unittest.mock import patch

import app as site


class QuartosTest(unittest.TestCase):
    def setUp(self):
        self.old_database_url = site.DATABASE_URL

    def tearDown(self):
        site.DATABASE_URL = self.old_database_url

    def test_catalogo_tem_24_quartos_e_192_vagas(self):
        quartos = site.build_quartos()
        meninas = [q for q in quartos if q['genero'] == 'Meninas']
        meninos = [q for q in quartos if q['genero'] == 'Meninos']
        self.assertEqual(len(quartos), 24)
        self.assertEqual(len(meninas), 12)
        self.assertEqual(len(meninos), 12)
        self.assertEqual(sum(q['capacidade'] for q in meninas), 96)
        self.assertEqual(sum(q['capacidade'] for q in meninos), 96)
        self.assertEqual(sum(q['capacidade'] for q in quartos), 192)

    def test_catalogo_aparece_sem_banco_mas_marcado_nao_sincronizado(self):
        site.DATABASE_URL = ''
        response = site.app.test_client().get('/api/quartos')
        self.assertEqual(response.status_code, 200)
        quartos = response.get_json()
        self.assertEqual(len(quartos), 24)
        self.assertTrue(all(q['vagas'] == 8 for q in quartos))
        self.assertTrue(all(q['sincronizado'] is False for q in quartos))

    def test_falha_de_conexao_nao_esconde_o_catalogo(self):
        site.DATABASE_URL = 'postgresql://example.invalid/db'
        with patch.object(site, 'query', side_effect=RuntimeError('conexão indisponível')):
            quartos = site.get_quartos_com_vagas()
        self.assertEqual(len(quartos), 24)
        self.assertTrue(all(q['sincronizado'] is False for q in quartos))

    def test_quarto_lotado_nunca_anuncia_vagas_negativas(self):
        site.DATABASE_URL = 'postgresql://example.invalid/db'
        ocupacao = [{'quarto_id': 'Q01', 'total': 8}, {'quarto_id': 'Q02', 'total': 9}]
        with patch.object(site, 'query', return_value=ocupacao):
            quartos = site.get_quartos_com_vagas()
        self.assertEqual(quartos[0]['vagas'], 0)
        self.assertEqual(quartos[1]['vagas'], 0)
        self.assertTrue(all(q['sincronizado'] for q in quartos))

    def test_nao_confirma_inscricao_sem_banco(self):
        site.DATABASE_URL = ''
        response = site.app.test_client().post('/api/inscricao', json={
            'nome': 'Pessoa Exemplo',
            'email': 'pessoa@example.com',
            'telefone': '11999999999',
            'quarto_id': 'Q01',
        })
        self.assertEqual(response.status_code, 503)
        self.assertIn('banco de dados', response.get_json()['error'])

    def test_pagina_informa_capacidade_de_cada_categoria(self):
        response = site.app.test_client().get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Meninas · 96 vagas'.encode(), response.data)
        self.assertIn('Meninos · 96 vagas'.encode(), response.data)


if __name__ == '__main__':
    unittest.main()
