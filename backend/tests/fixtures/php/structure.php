<?php
namespace App\Services;

use App\Contracts\Renderable;
use App\Support\Logger as AliasLogger;

interface Contract extends Renderable
{
}

trait TracksCalls
{
    public function track(): void
    {
        log_event();
    }
}

class Controller extends BaseController implements Renderable
{
    use TracksCalls;

    public function render(): string
    {
        $this->track();
        return helper()->format();
    }

    private function closureExample(): void
    {
        $closure = function ($value) { return $value; };
        $this->$dynamicMethod();
        $anonymous = new class extends BaseController {};
    }
}

function standalone(): void
{
    nested_call();
}
