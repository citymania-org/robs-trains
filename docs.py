from grf import *
from generate import g
import lib

f = open('docs/test.html', 'w', encoding='utf-8')

def save_sprite(sprite: FileSprite, tid):
    sprite: FileSprite
    img = sprite.make_rgba_image()
    bbox = img.getchannel('A').getbbox(alpha_only=True)
    img.crop(bbox).save(f'docs/sprites/{tid}.png')

def train_to_html(train: lib.Train):
    res = f'<article><h3>{train.name}</h3><div class="img_con"><img src="sprites/{train.id}.png"></div><p>{train.additional_text.replace('{BLACK}', '').replace('{GOLD}', '').replace('{}', '<br>')}</p><table><tr><td>{train._props.get('power')} hp</td></tr></table></article>\n'
    if False:
        sprite = train.liveries[0]['sprites'][6]
        save_sprite(sprite, train.id)
    return res

def group_to_html(group: VariantGroup):
    res = f'<article><h3>{group.name}</h3><div class="img_con">'
    for train in group.items:
        train: lib.Train
        if False:
            sprite = train.liveries[0]['sprites'][6]
            save_sprite(sprite, train.id)
        res += f'<img src="sprites/{train.id}.png">'
        for ap in train._articulated_parts:
            if not ap[0].startswith('_'):
                if False:
                    sprite = ap[2][0]['sprites'][6]
                    save_sprite(sprite, ap[0])
                res +=  f'<img class="articulated" src="sprites/{ap[0]}.png">'
    res += f'</div><p>{train.additional_text.replace('{BLACK}', '').replace('{GOLD}', '').replace('{}', '<br>')}</p><table><tr><td>{train._props.get('power')} hp</td></tr></table></article>\n'
    
    return res

res = '''
<html>
<head>
<style>

    * {
        box-sizing: border-box;
        height: 100%;
    }

    article {
        display: grid;
        grid-template-columns: 4fr 1fr;
        height: fit-content;
        grid-template-areas:
            "header header"
            "img table"
            "text table";
    }

    .img_con {
        display: flex;
        grid-area: img;
        height: fit-content;
        justify-content: flex-end;
        flex-wrap: wrap;
        align-items: baseline;
    }

    img {
        image-rendering: pixelated;
        width: fit-content;
        height: 100%;
        object-fit: cover;
        object-position: bottom;
        overflow: hidden;
        padding: 0.5%;
        padding-right: 0;
        padding-left: 1%;
    }

    .articulated {
        image-rendering: pixelated;
        width: fit-content;
        height: 100%;
        object-fit: cover;
        object-position: bottom;
        overflow: hidden;
        padding: 0.5%;
        padding-right: 0;
        padding-left: 0;
    }

    h3 {
        grid-area: header;
    }

    table {
        grid-area: table;
    }

    p {
        grid-area: text;
    }
</style>
<head>
<body>\n'''



for g in g.generators:
    if isinstance(g, lib.Train):
        sprite = g.liveries[0]['sprites'][2]
        sprite.prepare_files()
        for ap in g._articulated_parts:
            sprite = ap[2][0]['sprites'][6]
            sprite.prepare_files()
    if isinstance(g, lib.SetPurchaseOrder):
        for t in g.order:
        #for t in g._variant_group.values():
            if isinstance(t, lib.Train):
                res += train_to_html(t)
            elif isinstance(t, VariantGroup):
                res += group_to_html(t)


f.write(res)


    