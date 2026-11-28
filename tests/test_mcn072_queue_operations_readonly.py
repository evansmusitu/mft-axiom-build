import unittest
from qualification.mcn072_queue_operations_readonly import summarize_operations, aggregate_result


class ReadonlyOperationsTests(unittest.TestCase):
    def test_sums_provider_operation_types_without_inventing_message_ids(self):
        raw = {'data': {'viewer': {'accounts': [{'queueMessageOperationsAdaptiveGroups': [
            {'count': 7, 'dimensions': {'actionType': 'WriteMessage', 'consumerType': None, 'outcome': None}},
            {'count': 5, 'dimensions': {'actionType': 'ReadMessage', 'consumerType': 'worker', 'outcome': None}},
            {'count': 3, 'dimensions': {'actionType': 'DeleteMessage', 'consumerType': 'worker', 'outcome': 'success'}},
            {'count': 1, 'dimensions': {'actionType': 'DeleteMessage', 'consumerType': 'worker', 'outcome': 'fail'}}
        ]}]}}}
        summary = summarize_operations(raw)
        self.assertEqual(summary['write_operations'], 7)
        self.assertEqual(summary['worker_read_operations'], 5)
        self.assertEqual(summary['worker_delete_success_operations'], 3)
        self.assertEqual(summary['worker_delete_fail_operations'], 1)
        self.assertFalse(summary['provider_message_id_ack_chronology_verified'])
        self.assertFalse(summary['mcn072_qualified'])

    def test_graphql_errors_fail_closed(self):
        result = aggregate_result({'errors': [{'message': 'forbidden'}]}, 200)
        self.assertEqual(result['observation_status'], 'PROVIDER_GRAPHQL_ERRORS')
        self.assertFalse(result['mcn072_qualified'])

    def test_truncated_rows_are_not_complete(self):
        rows = [{'count': 1, 'dimensions': {'actionType': 'ReadMessage', 'consumerType': 'worker', 'outcome': None}}] * 10000
        result = summarize_operations({'data': {'viewer': {'accounts': [{'queueMessageOperationsAdaptiveGroups': rows}]}}})
        self.assertEqual(result['completeness'], 'INCOMPLETE_GROUP_LIMIT')
        self.assertFalse(result['mcn072_qualified'])

    def test_rejects_malformed_and_negative_operation_counts(self):
        for rows in [[{'count': -1, 'dimensions': {'actionType': 'ReadMessage'}}],
                     [{'count': True, 'dimensions': {'actionType': 'ReadMessage'}}],
                     [{'count': 1, 'dimensions': {'actionType': 'OtherAction'}}]]:
            with self.subTest(rows=rows):
                with self.assertRaises(ValueError):
                    summarize_operations({'data': {'viewer': {'accounts': [{'queueMessageOperationsAdaptiveGroups': rows}]}}})

    def test_http_denial_does_not_claim_zero_traffic(self):
        result = aggregate_result(None, 403)
        self.assertEqual(result['observation_status'], 'PROVIDER_HTTP_403')
        self.assertNotIn('write_operations', result)
        self.assertFalse(result['mcn072_qualified'])

    def test_provider_zero_groups_not_equal_qualified_zero_deliveries(self):
        result = summarize_operations({'data': {'viewer': {'accounts': [{'queueMessageOperationsAdaptiveGroups': []}]}}})
        self.assertEqual(result['read_operations'], 0)
        self.assertFalse(result['provider_message_id_ack_chronology_verified'])
        self.assertFalse(result['complete_real_fairness_window'])

if __name__ == '__main__':
    unittest.main()
