from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import requests_manager as rm
import test_requests_manager as fixtures


class MixedTests(unittest.TestCase):
    def test_long_run_and_short_tail(self):
        proposal = rm.mixed_units([(i,149) for i in range(1,43)]+[(i,26) for i in range(374,387)])
        self.assertEqual((proposal['count'],proposal['rest']), (42,13))
        self.assertIsNone(rm.mixed_units([(1,120),(2,121)]))
        self.assertIsNone(rm.mixed_units([(1,25),(2,26)]))
        for units in [[(1,120),(2,25)],[(1,120),(4,110)],[(1,190),(3,160),(20,21)]]:
            self.assertTrue(rm.mixed_units(units)['uncertain'])

    def test_mixed_approval_never_relabels_the_tail(self):
        f=fixtures.WorkflowTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        m=f.manager
        group=f.create(chapters=[1,2,3])['requestId']
        with m.db() as db:
            db.execute("UPDATE mm_requests SET approval='manual',state='downloaded' WHERE id=?",(group,))
        item=m.accessible(group,f.admin)
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        sources,reading=root/'mangas',root/'lecture'
        folder=sources/item['source_name']/item['title']
        folder.mkdir(parents=True)
        reading.mkdir()
        catalog=[]
        for i,(n,count) in enumerate([(1,120),(2,140),(374,23)],1):
            title=f'Chapitre {n}'
            catalog.append(dict(id=i,name=title,chapterNumber=n,isDownloaded=True))
            with ZipFile(folder/(title+'.cbz'),'w') as archive:
                for p in range(count):
                    archive.writestr(f'{p}.png', b'page')
        m.settings['assembly']={'enabled':True}
        self.enterContext(patch.dict(os.environ, MANGA_PUBLICATION_ROOT=str(root),
            MANGA_ASSEMBLY_SOURCES=str(sources),MANGA_ASSEMBLY_OUTPUT=str(reading)))
        self.enterContext(patch.object(m,'local_chapters',return_value=catalog))
        m.publish_manga(item,sources,reading)
        proposal=rm.native_preview(m.database,item)
        for token in ('','stale'):
            with self.assertRaises(ValueError):
                m.confirm_native_volume_batch(item,'yes',{'mixed_token':token})
        self.assertFalse(rm.verified_volume_units(m.database,item))
        m.confirm_native_volume_batch(item,'yes',{'mixed_token':proposal['token']})
        m.publish_manga(item,sources,reading)
        self.assertEqual(rm.native_volumes(m.database,item),[1,2])
        self.assertEqual(len(rm.registered_chapters(m.database,item)),1)
        self.assertTrue((reading/item['title']/'Chapitre 374.cbz').samefile(folder/'Chapitre 374.cbz'))
