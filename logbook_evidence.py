#!/usr/bin/env python3
"""Export a read-only SQL Server logbook snapshot for NCI recovery review.

Credentials are prompted, never saved. The recovery batch uses the snapshot
offline; it does not need a database password or an LLM.
"""
import argparse
from datetime import datetime,timezone
import json
import os
from pathlib import Path
from logbook_client import connect,password_for


def read_snapshot(connection,server,first,last,run=None):
    cursor=connection.cursor()
    scope='([SHOT] BETWEEN ? AND ?)'
    parameters=[first,last]
    if run is not None:
        scope+=' OR [RUN]=?'
        parameters.append(run)
    query=('SELECT [USERNAME],[ENTERED],[VOIDED],[RUN],[SHOT],[TOPIC],'
           'CAST([TEXT] AS VARCHAR(MAX)) AS [TEXT],[DBKEY],'
           'CONVERT(VARCHAR(36),[GUID]) AS [GUID] FROM [dbo].[ENTRIES] WHERE '+scope+
           ' ORDER BY [ENTERED],[DBKEY]')
    cursor.execute(query,parameters)
    columns=[col[0].lower() for col in cursor.description]
    rows=[dict(zip(columns,row)) for row in cursor.fetchall()]
    return dict(format_version=1,source=dict(server=server,database='logbook',table='dbo.ENTRIES'),
                  fetched_utc=datetime.now(timezone.utc).isoformat(),query=query,parameters=parameters,rows=rows)


def save_snapshot(path,snapshot):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(descriptor,'w') as stream:
        json.dump(snapshot,stream,indent=2,default=lambda value:value.isoformat())
        stream.write('\n')


def fetch(args):
    config=vars(args)
    password=password_for(config)
    with connect(config,password) as db:
        snapshot=read_snapshot(db,args.server,args.from_shot,args.to_shot,args.run)
    del password
    save_snapshot(args.out,snapshot)
    rows=snapshot['rows']
    print(json.dumps(dict(snapshot=str(Path(args.out).resolve()),entries=len(rows),
                          runs=sorted({row['run'] for row in rows if row['run'] is not None}),
                          voided=sum(row['voided'] is not None for row in rows)),indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server',default='red.psfc.mit.edu')
    parser.add_argument('--port',type=int,default=1433)
    parser.add_argument('--user',default='jas')
    parser.add_argument('--driver',help='FreeTDS driver name or shared-library path; detected on Linux/macOS')
    parser.add_argument('--from-shot',type=int,required=True)
    parser.add_argument('--to-shot',type=int,required=True)
    parser.add_argument('--run',type=int,help='also include all entries with this RUN value')
    parser.add_argument('--out',required=True)
    fetch(parser.parse_args())


if __name__=='__main__':main()
