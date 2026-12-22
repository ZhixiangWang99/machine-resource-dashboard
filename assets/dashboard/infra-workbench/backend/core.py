# Copyright (c) 2026 Infra Workbench contributors
# SPDX-License-Identifier: MIT
# Adapted from https://github.com/addsubmuldiv/infra-workbench for MachineBoard.
import re

MIB = 1024 ** 2


def number(value):
    try:
        return float(value.strip())
    except (ValueError, AttributeError):
        return None


def parse_npu(raw):
    devices, current = [], None
    for line in raw.splitlines():
        # Older tools combine ID/name in one column; 26.x separates them.
        head = re.search(r'^\|\s*(\d+)(?:\s*\|\s*|\s+)(\S+)\s*\|\s*(OK|Warning|Alarm|Unknown|UNKNOWN)\s*\|\s*(?:[\d.]+|NA|N/A|-)\s+([\d.]+|NA|N/A|-)', line)
        if head:
            if current is not None:
                raise ValueError('NPU 芯片指标不完整，不能确认设备总数')
            current = dict(card_id=head[1], kind='NPU', name=head[2] if head[2].startswith('Ascend') else 'Ascend '+head[2],
                           health=head[3], temperature=number(head[4]), utilization=None,
                           processes=[], processes_known=False)
            continue
        if current and (re.search(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:', line) or re.search(r'\|\s*NA\s*\|', line)):
            columns = line.split('|')
            # The metrics are the final populated column in both layouts.
            values = columns[-2] if len(columns) > 3 else ''
            pairs = re.findall(r'(\d+)\s*/\s*(\d+)', values)
            util = re.match(r'\s*(\d+)', values)
            if pairs:
                used, total = map(int, pairs[-1])
                if total <= 0:
                    raise ValueError('NPU HBM 总量不可读取')
                chip_fields = columns[1].split()
                chip_id = chip_fields[0] if chip_fields and chip_fields[0].isdigit() else '0'
                physical_id = chip_fields[1] if len(chip_fields) == 2 and chip_fields[1].isdigit() else None
                current.update(memory_total=total*MIB, memory_used=used*MIB,
                               memory_free=(total-used)*MIB, utilization=int(util[1]) if util else None,
                               chip_id=chip_id, physical_id=physical_id)
                devices.append(current)
                current = None
    if current is not None or not devices:
        raise ValueError('无法识别完整的 npu-smi 设备输出')

    multi_chip = any(sum(other['card_id'] == d['card_id'] for other in devices) > 1 or d['chip_id'] != '0' for d in devices)
    for d in devices:
        d['uuid'] = 'npu-'+d['card_id']+'-'+d['chip_id']
        if d['physical_id'] is not None:
            d['id'] = 'phy:'+d['physical_id']
            d['display_id'] = d['physical_id']
        elif multi_chip:
            d['id'] = 'chip:'+d['card_id']+':'+d['chip_id']
            d['display_id'] = d['card_id']+'/'+d['chip_id']
        else:
            d['id'] = d['display_id'] = d['card_id']
    if len({d['id'] for d in devices}) != len(devices) or len({d['uuid'] for d in devices}) != len(devices):
        raise ValueError('NPU 设备编号重复，无法可靠区分芯片')

    process_table, block_rows, block_valid = False, [], False
    for line in raw.splitlines():
        if re.search(r'\|\s*NPU\s+Chip\s*\|\s*Process id\s*\|', line):
            process_table, block_rows, block_valid = True, [], False
            continue
        if process_table and re.fullmatch(r'\s*\+(?:=+\+)+\s*', line):
            # npu-smi groups all processes of a card between '=' borders.
            # A busy card omits empty dies; only a complete, valid block
            # proves those omitted dies have no reported compute processes.
            cards = {card for card, chip in block_rows}
            if block_valid and len(cards) == 1:
                for d in devices:
                    if d['card_id'] in cards:
                        d['processes_known'] = True
            block_rows, block_valid = [], True
            continue
        empty = re.search(r'No running processes found in NPU\s+(\d+)', line)
        proc = re.search(r'^\|\s*(\d+)\s+(\d+)\s*\|\s*(\d+)\s*\|\s*(.*?)\s*\|\s*(\d+)\s*\|', line)
        proc_new = re.search(r'^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(.*?)\s*\|\s*(\d+)\s*\|\s*(?:\d+|NA)\s*\|', line)
        if process_table:
            complete = re.fullmatch(r'\s*\|\s*(\d+)\s+(\d+)\s*\|\s*\d+\s*\|[^|]+\|\s*\d+\s*\|\s*(?:\d+|NA)\s*\|\s*', line)
            if complete and any(d['card_id'] == complete[1] and d['chip_id'] == complete[2] for d in devices):
                block_rows.append((complete[1], complete[2]))
            else:
                block_valid = False
        for d in devices:
            if empty and empty[1] == d['card_id']:
                d['processes_known'] = True
            if proc and proc[1] == d['card_id'] and proc[2] == d['chip_id']:
                d['processes_known'] = True
                d['processes'].append(dict(pid=int(proc[3]), name=proc[4], user=None, memory_used=int(proc[5])*MIB))
            if proc_new and proc_new[1] == d['card_id']:
                d['processes_known'] = True
                d['processes'].append(dict(pid=int(proc_new[2]), name=proc_new[3], user=None, memory_used=int(proc_new[4])*MIB))
    return devices
